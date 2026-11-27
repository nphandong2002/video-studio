"""HTTP API + static UI (FastAPI). Runs on 127.0.0.1 only."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from studio import __version__, backgrounds, cloud, media, ocr, voice
from studio import settings as settings_store
from studio.browser import browsers, profile_exists
from studio.events import bus
from studio.paths import JOBS, WEB, ffmpeg_exe, resolve
from studio.service import registry, studio
from studio.text.speech import spoken

app = FastAPI(title="Video Studio", version=__version__, docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=WEB), name="static")
app.mount("/files/jobs", StaticFiles(directory=JOBS), name="jobs")


@app.exception_handler(RuntimeError)
async def _runtime_error(_: Request, exc: RuntimeError) -> JSONResponse:
    return JSONResponse({"error": str(exc)}, status_code=409)


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})


# ---- state & settings --------------------------------------------------------------------


@app.get("/api/state")
async def state() -> dict[str, Any]:
    cfg = settings_store.load()
    return {
        "version": __version__,
        "settings": cfg.public(),
        "cloud": cloud_status(),
        "voices": [v.as_dict() for v in voice.all_voices()],
        "vieneu": voice.vieneu_available(),
        "ocr": ocr.available(),
        "presets": [
            {"id": p.id, "name": p.name, "desc": p.desc, "color": p.color}
            for p in backgrounds.PRESETS
        ],
        "profile": profile_exists(),
        "login_open": browsers.login_open,
        "ffmpeg": ffmpeg_exe(),
        "nvenc": await media.encoder_works("h264_nvenc"),
        **studio.state(),
    }


@app.post("/api/settings")
async def save_settings(changes: dict[str, Any]) -> dict[str, Any]:
    try:
        return settings_store.update(changes).public()
    except ValueError as exc:
        raise HTTPException(400, f"Cài đặt không hợp lệ: {exc}") from exc


# ---- jobs ----------------------------------------------------------------------------------


@app.post("/api/scan")
async def scan(body: dict[str, Any]) -> dict[str, Any]:
    url = str(body.get("url") or settings_store.load().url).strip()
    if not url:
        raise HTTPException(400, "Hãy dán link bài viết Threads.")
    settings_store.update({"url": url})
    studio.start_scan(url)
    return {"ok": True}


@app.post("/api/auto")
async def auto(body: dict[str, Any]) -> dict[str, Any]:
    url = str(body.get("url") or settings_store.load().url).strip()
    if not url:
        raise HTTPException(400, "Hãy dán link bài viết Threads.")
    settings_store.update({"url": url})
    studio.start_auto(url)
    return {"ok": True}


@app.post("/api/render")
async def render(body: dict[str, Any]) -> dict[str, Any]:
    studio.start_render(list(body.get("boxes") or []))
    return {"ok": True}


@app.post("/api/batch")
async def batch(body: dict[str, Any]) -> dict[str, Any]:
    text = str(body.get("urls") or "")
    settings_store.update({"batch_urls": text})
    return {"ok": True, "count": studio.start_batch(text)}


@app.post("/api/lines")
async def lines(body: dict[str, Any]) -> dict[str, Any]:
    """Cut positions of a box's picture, for "Hiện từng dòng"."""
    cuts = body.get("cuts")
    if isinstance(cuts, list):
        cuts = sorted(min(1.0, max(0.01, float(c))) for c in cuts)
    else:
        cuts = None
    steps = await studio.detect_lines(str(body.get("box_id") or ""),
                                      read=bool(body.get("read", True)), cuts=cuts)
    return {"steps": steps}


@app.get("/api/memes")
async def memes() -> list[dict[str, Any]]:
    items = cloud.library(settings_store.load(), "memes")
    out = []
    for path in items:
        suffix = path.suffix.lower()
        kind = "gif" if suffix == ".gif" else "image" if suffix in (".png", ".webp") else "video"
        out.append({"name": path.name, "url": registry.url(path), "kind": kind})
    return out


@app.post("/api/stop")
async def stop() -> dict[str, Any]:
    return {"stopped": studio.stop()}


@app.get("/api/projects")
async def projects() -> list[dict[str, Any]]:
    items = []
    for folder in sorted(JOBS.iterdir(), reverse=True)[:30]:
        if (folder / "project.json").is_file():
            items.append({"id": folder.name})
    return items


@app.post("/api/projects/{project_id}/open")
async def open_project(project_id: str) -> dict[str, Any]:
    try:
        data = studio.open_project(project_id).as_dict()
    except (OSError, ValueError) as exc:
        raise HTTPException(404, "Không mở được dự án.") from exc
    bus.emit("project", {"project": data})
    return data


# ---- voices ---------------------------------------------------------------------------------


@app.post("/api/tts")
async def tts(body: dict[str, Any]) -> dict[str, Any]:
    cfg = settings_store.load()
    voice_id = str(body.get("voice") or "")
    if not voice_id:  # a box: the voice it would get
        voice_id = (
            cfg.voice_post if body.get("kind") == "post" else cfg.voice_comment
        ) if cfg.voice_mode == "fixed" else (cfg.voice_pool or ["edge:hoaimy"])[0]
    text = spoken(str(body.get("text") or voice.SAMPLE_SENTENCE), cfg.dictionary)
    if not text:
        raise HTTPException(400, "Box không có chữ để đọc.")
    speed = float(body.get("speed") or cfg.speed)
    try:
        [path] = await voice.synthesize([(text[:1500], voice_id)], speed=speed,
                                        work=JOBS.parent / "tts_tmp")
    except voice.VoiceError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"url": registry.url(path), "voice": voice.get_voice(voice_id).name}


# ---- media & previews ----------------------------------------------------------------------


@app.get("/api/media/{token}/{name}")
async def media_file(token: str, name: str) -> FileResponse:
    path = registry.get(token)
    if path is None or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path)


@app.get("/api/presets/{preset_id}/thumb.jpg")
async def preset_thumb(preset_id: str) -> FileResponse:
    if preset_id not in backgrounds.PRESET_BY_ID:
        raise HTTPException(404)
    return FileResponse(await backgrounds.preset_thumb(preset_id),
                        headers={"Cache-Control": "max-age=86400"})


@app.get("/api/preview/background")
async def preview_background() -> dict[str, Any]:
    cfg = settings_store.load()
    import random

    rng = random.Random()  # noqa: S311
    path: Path | None = None
    label = ""
    if cfg.bg_source == "file":
        path = resolve(cfg.bg_file)
        label = "File video"
    elif cfg.bg_source == "folder":
        clips = cloud.library(cfg, "backgrounds")
        path = rng.choice(clips) if clips else None
        label = "Thư mục (ngẫu nhiên)"
    if path is None or not path.is_file():
        path = await backgrounds.preset_clip(cfg.bg_preset)
        label = backgrounds.PRESET_BY_ID.get(cfg.bg_preset, backgrounds.PRESETS[0]).name
    return {"url": registry.url(path), "name": path.name, "label": label}


@app.get("/api/preview/meme")
async def preview_meme() -> dict[str, Any]:
    import random

    cfg = settings_store.load()
    items = cloud.library(cfg, "memes")
    if not items:
        return {"url": None}
    path = random.Random().choice(items)  # noqa: S311
    return {"url": registry.url(path), "name": path.name, "gif": path.suffix.lower() == ".gif"}


@app.get("/api/folder-info")
async def folder_info() -> dict[str, Any]:
    cfg = settings_store.load()
    counts: dict[str, Any] = {kind: len(cloud.library(cfg, kind)) for kind in cloud.KINDS}
    counts["cloud"] = cloud_status()
    return counts


# ---- Nextcloud shared library -------------------------------------------------------------

_cloud: dict[str, Any] = {"syncing": False, "last": None, "error": None, "remote": None}


def cloud_status() -> dict[str, Any]:
    cfg = settings_store.load()
    return {
        **_cloud,
        "configured": cloud.configured(cfg),
        "mirror": {
            kind: len(backgrounds.files_in(cloud.mirror_dir(kind), cloud.suffixes(kind)))
            for kind in cloud.KINDS
        },
    }


def _cloud_log(message: str, percent: float | None) -> None:
    bus.log("CLOUD", message, percent)


async def run_cloud_sync() -> None:
    if _cloud["syncing"]:
        return
    _cloud.update(syncing=True, error=None)
    bus.emit("cloud", cloud_status())
    try:
        report = await cloud.sync(settings_store.load(), _cloud_log)
        _cloud.update(last=time.strftime("%H:%M %d/%m"), remote=report.remote)
        failed = f", lỗi {report.failed}" if report.failed else ""
        bus.log("CLOUD", f"Đồng bộ xong: tải về {report.downloaded}, tải lên "
                         f"{report.uploaded} file{failed}.", 100)
    except cloud.CloudError as exc:
        _cloud["error"] = exc.message
        bus.log("LỖI", f"Nextcloud: {exc.message}")
    except Exception as exc:  # noqa: BLE001
        _cloud["error"] = f"{type(exc).__name__}: {exc}"
        bus.log("LỖI", f"Nextcloud: {_cloud['error']}")
    finally:
        _cloud["syncing"] = False
        bus.emit("cloud", cloud_status())
        bus.emit("folders", {})


@app.post("/api/cloud/check")
async def cloud_check() -> dict[str, Any]:
    try:
        async with cloud.Nextcloud(settings_store.load()) as client:
            root = await client.check()
    except cloud.CloudError as exc:
        raise HTTPException(400, exc.message) from exc
    bus.log("CLOUD", f"Kết nối Nextcloud OK, thư mục dùng chung: {root}")
    return {"ok": True, "root": root}


@app.post("/api/cloud/sync")
async def cloud_sync() -> dict[str, Any]:
    if not cloud.configured(settings_store.load()):
        raise HTTPException(400, "Hãy bật Nextcloud và nhập đủ tên đăng nhập + app password.")
    asyncio.create_task(run_cloud_sync())  # noqa: RUF006
    return {"ok": True}


@app.on_event("startup")
async def _auto_sync() -> None:
    cfg = settings_store.load()
    if cloud.configured(cfg) and cfg.nc_auto_sync:
        asyncio.create_task(run_cloud_sync())  # noqa: RUF006


# ---- desktop helpers -----------------------------------------------------------------------

_pick_lock = threading.Lock()
FILTERS = {
    "video": [("Video", "*.mp4 *.mov *.mkv *.webm *.m4v *.avi"), ("Tất cả", "*.*")],
    "audio": [("Âm thanh", "*.mp3 *.m4a *.aac *.wav *.ogg *.flac *.opus"), ("Tất cả", "*.*")],
}


def _pick(kind: str, filter_name: str, initial: str | None) -> str:
    import tkinter as tk
    from tkinter import filedialog

    with _pick_lock:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            if kind == "folder":
                chosen = filedialog.askdirectory(parent=root, initialdir=initial or None,
                                                 title="Chọn thư mục")
            else:
                chosen = filedialog.askopenfilename(
                    parent=root, initialdir=initial or None, title="Chọn file",
                    filetypes=FILTERS.get(filter_name, [("Tất cả", "*.*")]),
                )
        finally:
            root.destroy()
    return chosen or ""


@app.post("/api/pick")
async def pick(body: dict[str, Any]) -> dict[str, Any]:
    kind = "folder" if body.get("kind") == "folder" else "file"
    initial = resolve(body.get("initial"))
    start = None
    if initial is not None:
        start = str(initial if initial.is_dir() else initial.parent)
    path = await asyncio.to_thread(_pick, kind, str(body.get("filter") or ""), start)
    return {"path": path}


@app.post("/api/open")
async def open_path(body: dict[str, Any]) -> dict[str, Any]:
    """Open the output folder, or show a video file in Explorer."""
    target = str(body.get("target") or "output")
    if target == "output":
        path = resolve(settings_store.load().output_dir)
        if path is None:
            raise HTTPException(400)
        path.mkdir(parents=True, exist_ok=True)
        _reveal(path, select=False)
        return {"ok": True}
    path = Path(target)
    known = {studio.last_result.get("path") if studio.last_result else None} | {
        i.video_path for i in studio.batch
    }
    if str(path) not in known or not path.is_file():
        raise HTTPException(404, "Không tìm thấy file.")
    _reveal(path, select=True)
    return {"ok": True}


def _reveal(path: Path, *, select: bool) -> None:
    if sys.platform == "win32":
        if select:
            subprocess.Popen(["explorer", "/select,", str(path)])  # noqa: S603,S607
        else:
            os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R" if select else "", str(path)])  # noqa: S603,S607
    else:
        subprocess.Popen(["xdg-open", str(path.parent if select else path)])  # noqa: S603,S607


@app.post("/api/login")
async def login() -> dict[str, Any]:
    if browsers.login_open:
        return {"ok": True}

    async def run() -> None:
        bus.log("CHROME", "Đã mở Chrome: đăng nhập Threads rồi ĐÓNG cửa sổ để lưu phiên.")
        bus.emit("profile", {"login_open": True, "profile": profile_exists()})
        try:
            await browsers.open_login()
            settings_store.update({"use_profile": True})
            bus.log("CHROME", "Đã lưu Chrome Profile. Quét bài sẽ dùng phiên đăng nhập này.")
        except Exception as exc:  # noqa: BLE001
            bus.log("LỖI", f"Không mở được Chrome đăng nhập: {exc}")
        bus.emit("profile", {"login_open": False, "profile": profile_exists()})

    asyncio.create_task(run())  # noqa: RUF006 - lives until the window closes
    return {"ok": True}


# ---- live events --------------------------------------------------------------------------


@app.get("/api/events")
async def events(request: Request) -> StreamingResponse:
    queue = bus.subscribe()

    async def stream():  # type: ignore[no-untyped-def]
        try:
            yield "retry: 2000\n\n"
            while True:
                if await request.is_disconnected():
                    return
                try:
                    item = await asyncio.wait_for(queue.get(), 15)
                    yield f"data: {item}\n\n"
                except TimeoutError:
                    yield ": ping\n\n"
        finally:
            bus.unsubscribe(queue)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.post("/api/log/clear")
async def clear_log() -> dict[str, Any]:
    bus.clear()
    return {"ok": True}
