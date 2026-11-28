"""Start the studio: local server + an app window (Edge / Chrome in app mode).

    python -m studio              # opens the window
    python -m studio --no-window  # server only, open http://127.0.0.1:<port> yourself
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn

from studio import cards, lan
from studio import settings as settings_store
from studio.browser import browsers
from studio.paths import DATA


def free_port(preferred: int, host: str = "127.0.0.1") -> int:
    with socket.socket() as sock:
        try:
            sock.bind((host, preferred))
            return preferred
        except OSError:
            sock.bind((host, 0))
            return int(sock.getsockname()[1])


def app_browser() -> str | None:
    candidates = [
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
    ]
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return shutil.which("msedge") or shutil.which("google-chrome") or shutil.which("chromium")


def open_window(url: str) -> subprocess.Popen[bytes] | None:
    exe = app_browser()
    if exe is None:
        webbrowser.open(url)
        return None
    profile = DATA / "app-window"
    return subprocess.Popen(  # noqa: S603
        [exe, f"--app={url}", f"--user-data-dir={profile}", "--window-size=1680,1020",
         "--no-first-run", "--no-default-browser-check", "--disable-features=Translate"],
    )


async def main(port: int, window: bool, host: str = "127.0.0.1") -> None:
    url = f"http://127.0.0.1:{port}"
    cards.BASE_URL = url
    lan.state.update(host=host, port=port)
    from studio.server import app

    config = uvicorn.Config(app, host=host, port=port, log_level="warning",
                            access_log=False)
    server = uvicorn.Server(config)
    serving = asyncio.create_task(server.serve())
    while not server.started and not serving.done():
        await asyncio.sleep(0.1)
    if not server.started:
        # Port taken while starting (run.bat clicked twice): use the studio that won it.
        with contextlib.suppress(BaseException):
            serving.result()
        for _ in range(60):
            if running_studio(port):
                if window:
                    open_window(url)
                return
            await asyncio.sleep(0.5)
        print(f"Không mở được cổng {port}: đang có ứng dụng khác dùng. Thử: run.bat --port 8800",
              flush=True)
        return
    print(f"Video Studio đang chạy: {url}  (Ctrl+C để thoát)", flush=True)
    for link in lan.urls():
        print(f"Mở từ máy khác trong mạng: {link}", flush=True)
    process = open_window(url) if window else None
    try:
        if process is not None:
            opened = time.time()
            while process.poll() is None and not serving.done():
                await asyncio.sleep(0.5)
            # A window that closed within seconds was handed to a running browser:
            # keep serving. Otherwise closing the window quits the app.
            if time.time() - opened > 5 and not serving.done():
                server.should_exit = True
        await serving
    finally:
        with contextlib.suppress(Exception):
            await browsers.stop()


LOG_FILE = DATA / "studio.log"


def quiet_console() -> None:
    """pythonw (run.bat) has no console: write output to data/studio.log instead."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    DATA.mkdir(parents=True, exist_ok=True)
    log = open(LOG_FILE, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    sys.stdout = sys.stdout or log
    sys.stderr = sys.stderr or log


def running_studio(port: int) -> bool:
    """True when a Video Studio is already serving on this port."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=3) as reply:  # noqa: S310
            return b'"settings"' in reply.read(4096)
    except Exception:  # noqa: BLE001
        return False


def run() -> None:
    parser = argparse.ArgumentParser(prog="studio")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-window", action="store_true")
    parser.add_argument("--host", default=None,
                        help="0.0.0.0 = mở cho máy khác trong mạng (mặc định: server_host "
                             "trong data/settings.json, 127.0.0.1)")
    args = parser.parse_args()
    quiet_console()
    host = args.host or settings_store.load().server_host
    if not args.no_window and free_port(args.port, host) != args.port:
        # Port busy: when it is a studio (maybe still starting), open a window on it
        # instead of starting a second server; otherwise fall back to a free port.
        for _ in range(20):
            if running_studio(args.port):
                open_window(f"http://127.0.0.1:{args.port}")
                return
            time.sleep(0.5)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if sys.platform == "win32":
        with contextlib.suppress(Exception):
            sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main(free_port(args.port, host), not args.no_window, host))


if __name__ == "__main__":
    run()
