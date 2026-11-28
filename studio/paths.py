"""Where things live. Relative paths in the settings are relative to the project root."""

from __future__ import annotations

import os
import shutil
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
DATA = ROOT / "data"
JOBS = DATA / "jobs"
PRESETS = DATA / "presets"
TTS_CACHE = DATA / "tts_cache"
PROFILE = DATA / "chrome-profile"
SETTINGS_FILE = DATA / "settings.json"
SOCIAL_PROFILE = DATA / "social-profile"  # browser profile logged into the social sites
SOCIAL_FILE = DATA / "social.json"  # login status + post history
YOUTUBE_TOKEN = DATA / "youtube_token.json"  # OAuth refresh token (YouTube API)
ASSETS = ROOT / "assets"

for folder in (DATA, JOBS, PRESETS, TTS_CACHE, ASSETS / "memes", ASSETS / "bgm",
               ASSETS / "backgrounds", ROOT / "output"):
    folder.mkdir(parents=True, exist_ok=True)


def resolve(path: str | os.PathLike[str] | None) -> Path | None:
    """A user path ("./assets/memes", "D:/clips/a.mp4") as an absolute path."""
    if not path:
        return None
    candidate = Path(os.path.expandvars(os.path.expanduser(str(path).strip().strip('"'))))
    if not candidate.is_absolute():
        candidate = ROOT / candidate
    return candidate.resolve()


@lru_cache(maxsize=1)
def ffmpeg_exe() -> str:
    """FFMPEG env var, then ffmpeg on PATH, then the build bundled with imageio-ffmpeg."""
    configured = os.environ.get("FFMPEG")
    if configured and Path(configured).is_file():
        return configured
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - reported to the user by the UI
        return "ffmpeg"
