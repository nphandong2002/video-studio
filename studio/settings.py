"""User settings, kept in data/settings.json and edited from the UI."""

from __future__ import annotations

import json
import threading
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from studio.paths import SETTINGS_FILE


class Settings(BaseModel):
    # 1. Source
    link_mode: Literal["single", "batch"] = "single"
    url: str = ""
    batch_urls: str = ""
    comments: int = Field(default=8, ge=0, le=30)
    batch_comments: int = Field(default=6, ge=0, le=30)
    concurrency: int = Field(default=2, ge=1, le=6)
    use_profile: bool = False  # capture with the logged-in Chrome profile
    hide_identity: bool = False

    # 2. Voices
    voice_mode: Literal["random", "fixed"] = "random"
    voice_pool: list[str] = Field(
        default_factory=lambda: ["edge:ngot-ngao", "edge:hoat-ngon", "edge:thanh-nien"]
    )
    voice_post: str = "edge:hoaimy"
    voice_comment: str = "edge:namminh"
    speed: float = Field(default=1.1, ge=0.8, le=1.5)
    dictionary: dict[str, str] = Field(default_factory=dict)
    speaker_voices: bool = True  # each speaker of a chat / comment screenshot: own voice

    # Text in pictures (VietOCR)
    ocr_enabled: bool = True
    ocr_model: Literal["vgg_seq2seq", "vgg_transformer"] = "vgg_seq2seq"

    # 3. Background, memes, layout
    layout: Literal["card", "card_meme"] = "card"
    bg_source: Literal["folder", "file", "preset"] = "preset"
    bg_folder: str = "./assets/backgrounds"
    bg_file: str = ""
    bg_preset: str = "aurora"
    meme_folder: str = "./assets/memes"
    meme_count: int = Field(default=10, ge=1, le=50)
    meme_order: Literal["random", "sequential"] = "random"
    meme_auto_percent: int = Field(default=35, ge=0, le=100)  # boxes given a random meme
    meme_max_seconds: float = Field(default=3.5, ge=0.5, le=15)
    meme_volume: int = Field(default=80, ge=0, le=150)
    meme_chroma: bool = False  # key out a green-screen background
    bgm_mode: Literal["off", "file", "folder"] = "folder"
    bgm_file: str = ""
    bgm_folder: str = "./assets/bgm"
    bgm_volume: int = Field(default=14, ge=0, le=100)
    card_theme: Literal["light", "dark"] = "light"
    card_style: Literal["redraw", "screenshot"] = "redraw"
    card_width: int = Field(default=88, ge=60, le=98)  # % of the frame width
    nvenc: bool = False
    quality: Literal["fast", "balanced", "high"] = "balanced"
    output_dir: str = "./output"

    # 4. Shared library on Nextcloud (WebDAV + app password)
    nc_enabled: bool = False
    nc_url: str = "https://nextcloud.iceteaofyoureyes.io.vn"
    nc_user: str = ""
    nc_password: str = ""  # an app password, never the account password
    nc_root: str = "VideoStudio"
    nc_auto_sync: bool = True  # sync when the app starts
    nc_upload_output: bool = False  # upload every rendered video to <root>/output

    # 5. Social posting
    yt_mode: Literal["api", "browser"] = "api"
    yt_client_file: str = ""  # client_secret_*.json of a Google Cloud "Desktop app" client
    yt_privacy: Literal["public", "unlisted", "private"] = "public"
    social_targets: list[str] = Field(default_factory=list)  # platforms ticked to post to
    social_auto: bool = False  # post every rendered video to social_targets
    social_hashtags: str = "#threads #xuhuong #fyp"
    social_show_browser: bool = True  # watch the browser while it posts

    # Server: 127.0.0.1 = this computer only; 0.0.0.0 = other devices too (with the access
    # key of data/access_key.txt). Read at start-up; not editable from the UI.
    server_host: str = "127.0.0.1"

    def public(self) -> dict[str, Any]:
        """Settings for the UI: the app password is never sent back."""
        data = self.model_dump()
        data["nc_password"] = ""
        data["nc_has_password"] = bool(self.nc_password)
        return data


_lock = threading.Lock()
_current: Settings | None = None


def load() -> Settings:
    global _current
    with _lock:
        if _current is None:
            data: dict[str, Any] = {}
            if SETTINGS_FILE.is_file():
                try:
                    data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    data = {}
            try:
                _current = Settings.model_validate(data)
            except ValidationError:
                # Keep what is valid, drop the rest.
                clean = {}
                for key, value in data.items():
                    try:
                        Settings.model_validate({key: value})
                        clean[key] = value
                    except ValidationError:
                        pass
                _current = Settings.model_validate(clean)
        return _current


def update(changes: dict[str, Any]) -> Settings:
    """Apply a partial update (unknown keys ignored), save, return the new settings."""
    global _current
    merged = load().model_dump()
    changes = dict(changes)
    if not changes.get("nc_password") and not changes.get("nc_clear_password"):
        changes.pop("nc_password", None)  # an empty field keeps the saved app password
    if changes.get("nc_clear_password"):
        changes["nc_password"] = ""
    merged.update({k: v for k, v in changes.items() if k in Settings.model_fields})
    new = Settings.model_validate(merged)
    with _lock:
        _current = new
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(new.model_dump(), ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(SETTINGS_FILE)
    return new
