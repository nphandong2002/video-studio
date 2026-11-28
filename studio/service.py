"""What the UI asks for: scan a link, render the edited boxes, Auto A-Z, batch of links."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from studio import cloud
from studio.social import auto_post, default_caption
from studio import settings as settings_store
from studio.capture import CaptureError, Project, capture, parse_links
from studio.compose import RenderError, render_video
from studio import ocr
from studio.lines import auto_steps, clean_steps, read_picture
from studio.events import bus
from studio.media import MediaError
from studio.voice import VoiceError

log = logging.getLogger(__name__)


class MediaRegistry:
    """Local files the UI may play / show, addressed by a random token."""

    def __init__(self) -> None:
        self._by_token: dict[str, Path] = {}
        self._by_path: dict[Path, str] = {}

    def url(self, path: Path) -> str:
        path = path.resolve()
        token = self._by_path.get(path)
        if token is None:
            token = secrets.token_urlsafe(9)
            self._by_token[token] = path
            self._by_path[path] = token
        return f"/api/media/{token}/{path.name}"

    def get(self, token: str) -> Path | None:
        return self._by_token.get(token)


registry = MediaRegistry()


def _error_text(exc: BaseException) -> str:
    if isinstance(exc, (CaptureError, RenderError)):
        return exc.message
    if isinstance(exc, (VoiceError, MediaError)):
        return str(exc)
    return f"{type(exc).__name__}: {exc}"


@dataclass
class BatchItem:
    id: int
    url: str
    status: str = "waiting"  # waiting scan tts render done error stopped
    detail: str = "Đang chờ đến lượt..."
    video_url: str | None = None
    video_path: str | None = None
    seconds: float | None = None
    elapsed: float | None = None
    warnings: list[str] = field(default_factory=list)
    title: str = ""
    caption: str = ""


async def read_pictures(project: Project, cfg: Any, log_tag: str = "OCR",
                        prefix: str = "") -> int:
    """VietOCR on every box with one picture: steps with the text of each line / comment
    (user names apart). Returns how many boxes got text."""
    if not cfg.ocr_enabled or not ocr.available():
        return 0
    done = 0
    for number, box in enumerate(project.boxes):
        if len(box.images) != 1:
            continue
        path = project.folder / box.images[0]
        bus.log(log_tag, f"{prefix}Đang đọc chữ trong ảnh box #{number} (VietOCR)...")
        try:
            steps = await read_picture(path, cfg.ocr_model,
                                       lambda m: bus.log(log_tag, prefix + m))
        except ocr.OcrError as exc:
            bus.log("CẢNH BÁO", f"{prefix}{exc.message}")
            return done
        if not any(s["text"] for s in steps):
            continue
        box.steps, box.reveal = steps, True
        done += 1
        users = sorted({s["user"] for s in steps if s["user"]})
        bus.log(log_tag, f"{prefix}Box #{number}: {len(steps)} dòng"
                         + (f", người dùng: {', '.join(users)}" if users else ""))
    project.save()
    return done


def assign_memes(project: Project, cfg: Any) -> int:
    """Give ~meme_auto_percent of the boxes a random meme (a random line of a
    line-by-line box). Only when the meme library has something; returns how many."""
    import random

    if cfg.meme_auto_percent <= 0 or not cloud.library(cfg, "memes"):
        return 0
    rng = random.Random()  # noqa: S311
    count = 0
    for box in project.boxes:
        if rng.random() * 100 >= cfg.meme_auto_percent:
            continue
        if box.reveal and box.steps:
            rng.choice(box.steps)["meme"] = "random"
        else:
            box.meme = "random"
        count += 1
    project.save()
    return count


def post_text(project: Project) -> str:
    """The original post's text: the default title / caption of the video."""
    post = next((b for b in project.boxes if b.kind == "post"), None)
    return post.text if post else ""


async def share_video(cfg: Any, video: Path, prefix: str = "") -> str | None:
    """Upload a rendered video to Nextcloud when enabled; a failure is only a warning."""
    if not (cloud.configured(cfg) and cfg.nc_upload_output):
        return None
    bus.log("CLOUD", f"{prefix}Đang tải video lên Nextcloud: {video.name}...")
    try:
        remote = await cloud.upload_output(cfg, video)
    except cloud.CloudError as exc:
        bus.log("CẢNH BÁO", f"{prefix}Không tải được video lên Nextcloud: {exc.message}")
        return None
    bus.log("CLOUD", f"{prefix}Đã tải lên Nextcloud: {remote}", 100)
    return remote


class Studio:
    def __init__(self) -> None:
        self.project: Project | None = None
        self.task: asyncio.Task[None] | None = None
        self.busy_kind: str | None = None
        self.batch: list[BatchItem] = []
        self.last_result: dict[str, Any] | None = None

    # ---- state -------------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self.task is not None and not self.task.done()

    def state(self) -> dict[str, Any]:
        return {
            "busy": self.busy,
            "busy_kind": self.busy_kind if self.busy else None,
            "project": self.project.as_dict() if self.project else None,
            "batch": [asdict(i) for i in self.batch],
            "result": self.last_result,
        }

    def _start(self, kind: str, coro: Any) -> None:
        if self.busy:
            coro.close()
            raise RuntimeError("Đang có tác vụ chạy. Bấm 'Dừng' hoặc chờ xong.")
        self.busy_kind = kind
        bus.emit("busy", {"busy": True, "kind": kind})
        self.task = asyncio.create_task(self._guard(kind, coro))

    async def _guard(self, kind: str, coro: Any) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            bus.log("STOP", "Đã dừng theo yêu cầu.")
            bus.status("Đã dừng.", None, busy=False)
        except Exception as exc:  # noqa: BLE001 - shown in the console
            log.exception("%s failed", kind)
            bus.log("LỖI", _error_text(exc))
            bus.status(f"Lỗi: {_error_text(exc)}", None, busy=False)
        finally:
            bus.emit("busy", {"busy": False, "kind": kind})

    def stop(self) -> bool:
        if self.busy and self.task is not None:
            self.task.cancel()
            return True
        return False

    # ---- single link -------------------------------------------------------------------

    async def _scan(self, url: str) -> Project:
        cfg = settings_store.load()

        def progress(message: str, percent: float) -> None:
            bus.log("QUÉT", message, percent)
            bus.status(message, percent)

        bus.log("QUÉT", f"Bắt đầu quét: {url}")
        project = await capture(
            url, comments=cfg.comments, dark=cfg.card_theme == "dark",
            use_profile=cfg.use_profile, hide_identity=cfg.hide_identity, on_progress=progress,
        )  # fmt: skip
        await read_pictures(project, cfg)
        memes = assign_memes(project, cfg)
        if memes:
            bus.log("QUÉT", f"Đã gắn meme ngẫu nhiên cho {memes} box (đổi được trong từng box).")
        self.project = project
        bus.emit("project", {"project": project.as_dict()})
        bus.log("DONE", f"Quét bài thành công: 1 bài gốc + {len(project.boxes) - 1} bình luận viral!")
        bus.status(f"Quét hoàn tất: 1 bài gốc + {len(project.boxes) - 1} bình luận!", 100,
                   busy=False)
        return project

    def start_scan(self, url: str) -> None:
        self._start("scan", self._scan(url))

    async def _render(self, project: Project, boxes: list[dict[str, Any]]) -> None:
        cfg = settings_store.load().model_copy(deep=True)

        def report(tag: str, message: str, percent: float | None) -> None:
            bus.log(tag, message, percent)
            bus.status(message, percent)

        result = await render_video(project, boxes, cfg, report)
        for warning in result.warnings:
            bus.log("CẢNH BÁO", warning)
        remote = await share_video(cfg, result.video)
        title, caption = default_caption(post_text(project), cfg.social_hashtags)
        self.last_result = {
            "title": title,
            "caption": caption,
            "video_url": registry.url(result.video),
            "path": str(result.video),
            "name": result.video.name,
            "seconds": round(result.seconds, 1),
            "elapsed": round(result.elapsed, 1),
            "warnings": result.warnings,
            "remote": remote,
        }
        bus.emit("result", self.last_result)
        auto_post(result.video, post_text(project))
        bus.log("DONE", f"Xuất video thành công: {result.video.name} "
                        f"({result.seconds:.1f}s, mất {result.elapsed:.1f}s)", 100)
        bus.status(f"Hoàn tất: {result.video.name}", 100, busy=False)

    def start_render(self, edits: list[dict[str, Any]]) -> None:
        if self.project is None:
            raise RuntimeError("Chưa có bài viết. Hãy quét một link trước.")
        boxes = self._edited_boxes(self.project, edits)
        self._start("render", self._render(self.project, boxes))

    @staticmethod
    def _edited_boxes(project: Project, edits: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Selected boxes in the order of ``edits`` ([{id, text, selected}]), text edited."""
        by_id = {b["id"]: b for b in project.as_dict()["boxes"]}
        boxes = []
        for edit in edits:
            if isinstance(edit.get("text"), str):  # lone surrogates (half an emoji) -> "?"
                edit["text"] = (
                    edit["text"].encode("utf-16", "surrogatepass").decode("utf-16", "replace")
                )
            box = by_id.get(str(edit.get("id")))
            if box is None or not edit.get("selected", True):
                continue
            if isinstance(edit.get("text"), str):
                box["text"] = edit["text"]
            if "steps" in edit:
                box["steps"] = clean_steps(edit.get("steps"))
            if "reveal" in edit:
                box["reveal"] = bool(edit.get("reveal")) and bool(box["steps"])
            if "meme" in edit:
                box["meme"] = str(edit["meme"]) if edit.get("meme") else None
            boxes.append(box)
        # Keep the edits on disk, so a reload shows them.
        order = {str(e.get("id")): i for i, e in enumerate(edits)}
        for stored in project.boxes:
            edit = next((e for e in edits if str(e.get("id")) == stored.id), None)
            if edit is not None:
                stored.selected = bool(edit.get("selected", True))
                if isinstance(edit.get("text"), str):
                    stored.text = edit["text"]
                if "steps" in edit:
                    stored.steps = clean_steps(edit.get("steps"))
                if "reveal" in edit:
                    stored.reveal = bool(edit.get("reveal")) and bool(stored.steps)
                if "meme" in edit:
                    stored.meme = str(edit["meme"]) if edit.get("meme") else None
        project.boxes.sort(key=lambda b: order.get(b.id, 999))
        project.save()
        return boxes

    async def _auto(self, url: str) -> None:
        project = await self._scan(url)
        boxes = [b for b in project.as_dict()["boxes"] if b["selected"]]
        await self._render(project, boxes)

    def start_auto(self, url: str) -> None:
        self._start("auto", self._auto(url))

    async def detect_lines(self, box_id: str, *, read: bool = True,
                           cuts: list[float] | None = None) -> list[dict[str, Any]]:
        """Cut the box picture into lines (and read them with VietOCR when ``read``);
        with ``cuts``: keep those cuts, only read the text between them."""
        if self.project is None:
            raise RuntimeError("Chưa có bài viết.")
        box = next((b for b in self.project.boxes if b.id == box_id), None)
        if box is None:
            raise RuntimeError("Không tìm thấy box.")
        if not box.images:
            raise RuntimeError("Box này không có ảnh để chia dòng.")
        cfg = settings_store.load()
        if read and cfg.ocr_enabled and ocr.available():
            path = self.project.folder / box.images[0]
            bus.log("OCR", f"Đang đọc chữ trong ảnh của @{box.author} (VietOCR)...")
            try:
                steps = await read_picture(path, cfg.ocr_model,
                                           lambda m: bus.log("OCR", m), cuts)
            except ocr.OcrError as exc:
                raise RuntimeError(exc.message) from exc
            bus.log("OCR", f"Đọc xong {len(steps)} dòng.")
        else:
            steps = auto_steps(self.project.folder, {"images": box.images[:1]})
        return steps or [{"y": 1.0, "text": "", "user": "", "side": "center", "meme": None}]

    def open_project(self, project_id: str) -> Project:
        self.project = Project.load(project_id)
        return self.project

    # ---- batch -------------------------------------------------------------------------

    def _emit_batch(self) -> None:
        bus.emit("batch", {"items": [asdict(i) for i in self.batch]})

    async def _batch_one(self, item: BatchItem, slots: asyncio.Semaphore, total: int) -> None:
        async with slots:
            cfg = settings_store.load().model_copy(deep=True)
            started = time.time()
            prefix = f"[{item.id}/{total}]"
            item.status, item.detail = "scan", "Đang quét bài viết & bình luận..."
            self._emit_batch()
            bus.log("BATCH", f"Bắt đầu xử lý link {item.id}/{total}: {item.url}")
            try:
                def progress(message: str, percent: float) -> None:
                    item.detail = message
                    bus.log("QUÉT", f"{prefix} {message}", percent)
                    self._emit_batch()

                project = await capture(
                    item.url, comments=cfg.batch_comments, dark=cfg.card_theme == "dark",
                    use_profile=cfg.use_profile, hide_identity=cfg.hide_identity,
                    on_progress=progress,
                )  # fmt: skip
                await read_pictures(project, cfg, "OCR", prefix + " ")
                assign_memes(project, cfg)
                boxes = [b for b in project.as_dict()["boxes"] if b["selected"]]

                def report(tag: str, message: str, percent: float | None) -> None:
                    item.status = "tts" if tag == "TTS" else "render"
                    item.detail = message
                    if not message.startswith("Đang render video MP4..."):
                        bus.log(tag, f"{prefix} {message}", percent)
                    self._emit_batch()

                result = await render_video(project, boxes, cfg, report)
                item.status = "done"
                item.elapsed = round(time.time() - started, 1)
                item.detail = f"Thành công ({item.elapsed}s)"
                item.video_url = registry.url(result.video)
                item.video_path = str(result.video)
                item.seconds = round(result.seconds, 1)
                item.warnings = result.warnings
                item.title, item.caption = default_caption(post_text(project), cfg.social_hashtags)
                bus.log("DONE", f"{prefix} Xuất video: {result.video.name}", 100)
                await share_video(cfg, result.video, prefix + " ")
                auto_post(result.video, post_text(project), prefix + " ")
            except asyncio.CancelledError:
                item.status, item.detail = "stopped", "Đã dừng"
                self._emit_batch()
                raise
            except Exception as exc:  # noqa: BLE001
                log.exception("batch item failed")
                item.status, item.detail = "error", _error_text(exc)
                bus.log("LỖI", f"{prefix} {_error_text(exc)}")
            self._emit_batch()
            done = sum(1 for i in self.batch if i.status in ("done", "error"))
            bus.status(f"Hàng loạt: {done}/{total} link đã xử lý", done / total * 100)

    async def _run_batch(self) -> None:
        cfg = settings_store.load()
        slots = asyncio.Semaphore(cfg.concurrency)
        total = len(self.batch)
        bus.log("BATCH", f"Bắt đầu tạo hàng loạt {total} video Threads ({cfg.concurrency} luồng)...")
        bus.status(f"Hàng loạt: 0/{total} link đã xử lý", 0)
        tasks = [asyncio.create_task(self._batch_one(i, slots, total)) for i in self.batch]
        try:
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for item in self.batch:
                if item.status not in ("done", "error"):
                    item.status, item.detail = "stopped", "Đã dừng"
            self._emit_batch()
            raise
        ok = sum(1 for i in self.batch if i.status == "done")
        bus.log("DONE", f"Hàng loạt xong: {ok}/{total} video thành công.", 100)
        bus.status(f"Hàng loạt xong: {ok}/{total} video thành công.", 100, busy=False)

    def start_batch(self, text: str) -> int:
        links = parse_links(text)
        if not links:
            raise RuntimeError("Không có link Threads hợp lệ trong danh sách.")
        if self.busy:
            raise RuntimeError("Đang có tác vụ chạy. Bấm 'Dừng' hoặc chờ xong.")
        self.batch = [BatchItem(id=i + 1, url=u) for i, u in enumerate(links)]
        self._emit_batch()
        self._start("batch", self._run_batch())
        return len(links)


studio = Studio()
