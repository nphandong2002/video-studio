"""Social posting: connection status per platform, a queue of posts (one at a time) and
their history in data/social.json. YouTube goes through the official API or YouTube Studio
(setting ``yt_mode``); the others through the poster's logged-in browser."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from studio import settings as settings_store
from studio import youtube
from studio.events import bus
from studio.paths import SOCIAL_FILE
from studio.poster import SITES, PostError, PostJob, poster

log = logging.getLogger(__name__)
ORDER = ("tiktok", "youtube", "facebook", "instagram", "threads")
HISTORY = 100


@dataclass
class Post:
    id: str
    platform: str
    video: str
    title: str
    caption: str
    dry_run: bool = False
    status: str = "queued"  # queued running done error
    detail: str = "Đang chờ đến lượt..."
    url: str | None = None
    created: float = field(default_factory=time.time)
    finished: float | None = None


def default_caption(text: str, hashtags: str) -> tuple[str, str]:
    """(title, caption) from the post's text: the first line as the title, up to ~150
    characters of text, then the hashtags."""
    lines = [" ".join(line.split()) for line in (text or "").splitlines()]
    lines = [line for line in lines if line]
    title = lines[0] if lines else ""
    if len(title) > 90:
        title = title[:87].rsplit(" ", 1)[0] + "..."
    body = ""
    for line in lines:
        if len(body) + len(line) > 150:
            if not body:
                body = line[:147].rsplit(" ", 1)[0] + "..."
            break
        body = f"{body}\n{line}" if body else line
    caption = "\n\n".join(part for part in (body, hashtags.strip()) if part)
    return title or "Video", caption


class Social:
    def __init__(self) -> None:
        self.status: dict[str, bool] = dict.fromkeys(ORDER, False)
        self.checked: str | None = None
        self.posts: list[Post] = []
        self._queue: asyncio.Queue[Post] = asyncio.Queue()
        self._worker: asyncio.Task[None] | None = None
        self._load()

    # ---- persistence ---------------------------------------------------------------------

    def _load(self) -> None:
        try:
            data = json.loads(SOCIAL_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.status.update({k: bool(v) for k, v in (data.get("status") or {}).items()
                            if k in self.status})
        self.checked = data.get("checked")
        for item in data.get("posts") or []:
            try:
                post = Post(**item)
            except TypeError:
                continue
            if post.status in ("queued", "running"):  # the app closed meanwhile
                post.status, post.detail = "error", "Bị ngắt khi đóng app"
            self.posts.append(post)

    def _save(self) -> None:
        data = {"status": self.status, "checked": self.checked,
                "posts": [asdict(p) for p in self.posts[-HISTORY:]]}
        tmp = SOCIAL_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(SOCIAL_FILE)

    # ---- state ---------------------------------------------------------------------------

    def platforms(self) -> list[dict[str, Any]]:
        cfg = settings_store.load()
        out = []
        for key in ORDER:
            api = key == "youtube" and cfg.yt_mode == "api"
            account = youtube.account() if api else None
            out.append({
                "id": key,
                "name": SITES[key].name,
                "mode": "api" if api else "browser",
                "connected": bool(account) if api else self.status.get(key, False),
                "account": account,
            })
        return out

    def state(self) -> dict[str, Any]:
        return {
            "platforms": self.platforms(),
            "posts": [asdict(p) for p in reversed(self.posts[-HISTORY:])],
            "login_open": poster.login_open,
            "checked": self.checked,
        }

    def emit(self) -> None:
        bus.emit("social", self.state())

    def set_status(self, status: dict[str, bool]) -> None:
        self.status.update({k: v for k, v in status.items() if k in self.status})
        self.checked = time.strftime("%H:%M %d/%m")
        self._save()
        self.emit()

    # ---- connect -------------------------------------------------------------------------

    async def check(self) -> None:
        try:
            self.set_status(await poster.check())
        except PostError as exc:
            bus.log("LỖI", exc.message)

    async def login(self, platform: str) -> None:
        name = SITES[platform].name
        bus.log("MXH", f"Đã mở trình duyệt: đăng nhập {name} rồi ĐÓNG cửa sổ để lưu phiên.")
        self.emit()
        try:
            status = await poster.login(platform, self.set_status)
            if status:
                self.set_status(status)
            ok = self.status.get(platform)
            bus.log("MXH", f"{name}: {'đã kết nối' if ok else 'chưa thấy đăng nhập'}.")
        except PostError as exc:
            bus.log("LỖI", exc.message)
        except Exception as exc:  # noqa: BLE001
            log.exception("login failed")
            bus.log("LỖI", f"Không mở được trình duyệt đăng nhập: {exc}")
        self.emit()

    async def logout(self, platform: str) -> None:
        cfg = settings_store.load()
        if platform == "youtube" and cfg.yt_mode == "api":
            await youtube.disconnect()
        else:
            await poster.logout(platform)
            self.status[platform] = False
            self._save()
        bus.log("MXH", f"Đã ngắt kết nối {SITES[platform].name}.")
        self.emit()

    # ---- posting -------------------------------------------------------------------------

    def enqueue(self, video: Path, platforms: list[str], title: str, caption: str,
                *, dry_run: bool = False) -> list[Post]:
        wanted = [p for p in ORDER if p in platforms]
        if not wanted:
            raise RuntimeError("Hãy chọn ít nhất một nền tảng.")
        if not video.is_file():
            raise RuntimeError("Không tìm thấy file video.")
        added = []
        for platform in wanted:
            post = Post(id=secrets.token_hex(4), platform=platform, video=str(video),
                        title=title.strip(), caption=caption.strip(), dry_run=dry_run)
            self.posts.append(post)
            self._queue.put_nowait(post)
            added.append(post)
        self._save()
        self.emit()
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._work())
        return added

    def clear(self) -> None:
        self.posts = [p for p in self.posts if p.status in ("queued", "running")]
        self._save()
        self.emit()

    async def _work(self) -> None:
        while not self._queue.empty():
            post = self._queue.get_nowait()
            if post.status != "queued":
                continue
            await self._run(post)

    async def _run(self, post: Post) -> None:
        cfg = settings_store.load()
        name = SITES[post.platform].name
        tag = "MXH"
        video = Path(post.video)
        post.status, post.detail = "running", "Đang mở..."
        self.emit()

        def progress(message: str) -> None:
            post.detail = message
            bus.log(tag, f"{name}: {message}")
            self.emit()

        try:
            if not video.is_file():
                raise PostError("File video không còn trên máy.")
            if post.platform == "youtube" and cfg.yt_mode == "api":
                if post.dry_run:
                    youtube.load_client(cfg.yt_client_file)
                    if not youtube.account():
                        raise PostError("Chưa kết nối YouTube (API).")
                    url = ""
                else:
                    last = [-10.0]

                    def upload_progress(percent: float) -> None:
                        if percent - last[0] >= 10 or percent >= 100:
                            last[0] = percent
                            post.detail = f"Đang tải lên YouTube... {percent:.0f}%"
                            bus.log(tag, f"{name}: {post.detail}", round(percent))
                            self.emit()

                    url = await youtube.upload(cfg.yt_client_file, video, post.title or video.stem,
                                               post.caption, cfg.yt_privacy, upload_progress)
            else:
                url = await poster.post(
                    PostJob(post.platform, video, post.title or video.stem, post.caption,
                            privacy=cfg.yt_privacy, dry_run=post.dry_run),
                    progress, show=cfg.social_show_browser or post.dry_run,
                )  # fmt: skip
            post.status = "done"
            post.url = url or None
            post.detail = ("Chạy thử OK (chưa đăng)" if post.dry_run else "Đã đăng")
            if post.platform == "youtube" and cfg.yt_mode == "api" and not post.dry_run:
                post.detail += f" ({cfg.yt_privacy})"
            bus.log("DONE", f"{name}: {post.detail}" + (f" — {url}" if url else ""), 100)
        except (PostError, youtube.YouTubeError) as exc:
            post.status, post.detail = "error", exc.message
            bus.log("LỖI", f"{name}: {exc.message}")
        except Exception as exc:  # noqa: BLE001
            log.exception("post failed")
            post.status, post.detail = "error", f"{type(exc).__name__}: {exc}"
            bus.log("LỖI", f"{name}: {post.detail}")
        post.finished = time.time()
        self._save()
        self.emit()


social = Social()


def auto_post(video: Path, text: str, prefix: str = "") -> None:
    """After a render: queue posts to the ticked platforms when "Tự đăng" is on."""
    cfg = settings_store.load()
    if not cfg.social_auto or not cfg.social_targets:
        return
    title, caption = default_caption(text, cfg.social_hashtags)
    try:
        posts = social.enqueue(video, list(cfg.social_targets), title, caption)
    except RuntimeError as exc:
        bus.log("CẢNH BÁO", f"{prefix}Không tự đăng được: {exc}")
        return
    names = ", ".join(SITES[p.platform].name for p in posts)
    bus.log("MXH", f"{prefix}Đã xếp hàng tự đăng lên: {names}")
