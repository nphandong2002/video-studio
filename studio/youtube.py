"""YouTube Shorts through the official YouTube Data API v3.

The user makes an OAuth client of type "Desktop app" in their own Google Cloud project and
picks its client_secret_*.json in the app. Sign-in uses the loopback redirect of this local
server (PKCE); the refresh token is kept in data/youtube_token.json and never sent to the UI.

Google keeps every video uploaded by an unaudited API project private
(https://support.google.com/youtube/answer/7300965 / API audit), whatever privacy is asked.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from studio.paths import YOUTUBE_TOKEN, resolve

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - an endpoint, not a secret
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
SCOPES = ("https://www.googleapis.com/auth/youtube.upload "
          "https://www.googleapis.com/auth/youtube.readonly")
CALLBACK_PATH = "/api/social/youtube/callback"
CHUNK = 1024 * 1024

# Tests swap this for an httpx.MockTransport.
transport: httpx.AsyncBaseTransport | None = None


class YouTubeError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(60, read=300))


# ---- OAuth client file ---------------------------------------------------------------------


def load_client(path_text: str) -> tuple[str, str]:
    """(client_id, client_secret) from a client_secret_*.json downloaded from Google Cloud."""
    path = resolve(path_text)
    if path is None or not path.is_file():
        raise YouTubeError("Chưa chọn file client_secret (.json) của Google Cloud.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise YouTubeError("File client_secret không đọc được (không phải JSON).") from exc
    info = data.get("installed") or data.get("web")
    if not isinstance(info, dict) or not info.get("client_id") or not info.get("client_secret"):
        raise YouTubeError('File client_secret không đúng: tạo OAuth client loại "Desktop app" '
                           "rồi tải JSON về.")
    return str(info["client_id"]), str(info["client_secret"])


# ---- sign-in -------------------------------------------------------------------------------

_pending: dict[str, dict[str, str]] = {}  # state -> verifier, redirect, client


def auth_url(client_file: str, base_url: str) -> str:
    """The Google consent page; Google sends the user back to CALLBACK_PATH."""
    client_id, _ = load_client(client_file)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    state = secrets.token_urlsafe(16)
    redirect = base_url.rstrip("/") + CALLBACK_PATH
    _pending.clear()
    _pending[state] = {"verifier": verifier, "redirect": redirect, "client_file": client_file}
    query = {
        "client_id": client_id,
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": SCOPES,
        "access_type": "offline",
        "prompt": "consent",  # always hand out a refresh token
        "state": state,
        "code_challenge": challenge.decode().rstrip("="),
        "code_challenge_method": "S256",
    }
    return f"{AUTH_URL}?{urlencode(query)}"


async def finish_sign_in(code: str, state: str) -> str:
    """Exchange the code for tokens, save them; returns the channel name."""
    pending = _pending.pop(state, None)
    if pending is None:
        raise YouTubeError("Phiên đăng nhập đã hết hạn. Bấm Kết nối YouTube lại.")
    client_id, client_secret = load_client(pending["client_file"])
    async with _client() as http:
        reply = await http.post(TOKEN_URL, data={
            "code": code, "client_id": client_id, "client_secret": client_secret,
            "redirect_uri": pending["redirect"], "grant_type": "authorization_code",
            "code_verifier": pending["verifier"],
        })  # fmt: skip
        tokens = _json(reply, "Google từ chối đăng nhập")
        if not tokens.get("refresh_token"):
            raise YouTubeError("Google không trả refresh token. Thử Kết nối lại.")
        token = {
            "client_id": client_id,
            "refresh_token": tokens["refresh_token"],
            "access_token": tokens.get("access_token", ""),
            "expires_at": time.time() + float(tokens.get("expires_in", 0)) - 60,
        }
        token["channel"] = await _channel(http, token["access_token"])
    _save(token)
    return token["channel"]


async def _channel(http: httpx.AsyncClient, access_token: str) -> str:
    reply = await http.get(f"{API}/channels", params={"part": "snippet", "mine": "true"},
                           headers={"Authorization": f"Bearer {access_token}"})
    data = _json(reply, "Không đọc được kênh YouTube")
    items = data.get("items") or []
    if not items:
        raise YouTubeError("Tài khoản Google này chưa có kênh YouTube.")
    return str(items[0].get("snippet", {}).get("title") or "Kênh YouTube")


def _save(token: dict[str, Any]) -> None:
    tmp = YOUTUBE_TOKEN.with_suffix(".tmp")
    tmp.write_text(json.dumps(token), encoding="utf-8")
    tmp.replace(YOUTUBE_TOKEN)


def _load() -> dict[str, Any] | None:
    try:
        token = json.loads(YOUTUBE_TOKEN.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return token if isinstance(token, dict) and token.get("refresh_token") else None


def account() -> str | None:
    """The connected channel's name, or None."""
    token = _load()
    return str(token.get("channel") or "YouTube") if token else None


async def disconnect() -> None:
    token = _load()
    YOUTUBE_TOKEN.unlink(missing_ok=True)
    if token:
        try:
            async with _client() as http:
                await http.post(REVOKE_URL, data={"token": token["refresh_token"]})
        except httpx.HTTPError:
            pass  # the local copy is gone either way


async def _access_token(http: httpx.AsyncClient, client_file: str) -> str:
    token = _load()
    if token is None:
        raise YouTubeError("Chưa kết nối YouTube (API). Bấm Kết nối ở mục Đăng mạng xã hội.")
    if token.get("access_token") and float(token.get("expires_at", 0)) > time.time():
        return str(token["access_token"])
    client_id, client_secret = load_client(client_file)
    if client_id != token.get("client_id"):
        raise YouTubeError("File client_secret đã đổi: bấm Kết nối YouTube lại.")
    reply = await http.post(TOKEN_URL, data={
        "client_id": client_id, "client_secret": client_secret,
        "refresh_token": token["refresh_token"], "grant_type": "refresh_token",
    })  # fmt: skip
    if reply.status_code in (400, 401):
        raise YouTubeError("Phiên YouTube đã hết hạn (app Google ở chế độ Testing chỉ giữ 7 "
                           "ngày). Bấm Kết nối YouTube lại.")
    fresh = _json(reply, "Không làm mới được phiên YouTube")
    token["access_token"] = fresh["access_token"]
    token["expires_at"] = time.time() + float(fresh.get("expires_in", 3600)) - 60
    _save(token)
    return str(token["access_token"])


# ---- upload --------------------------------------------------------------------------------


def shorts_title(title: str) -> str:
    """At most 100 characters, no angle brackets, with #Shorts when it fits."""
    clean = " ".join(title.replace("<", "").replace(">", "").split()) or "Video"
    if "#shorts" not in clean.lower() and len(clean) <= 92:
        clean += " #Shorts"
    return clean[:100]


async def upload(client_file: str, video: Path, title: str, description: str,
                 privacy: str, progress: Callable[[float], None] | None = None) -> str:
    """Upload a video; returns its Shorts URL."""
    size = video.stat().st_size
    meta = {
        "snippet": {"title": shorts_title(title), "description": description[:5000],
                    "categoryId": "24"},  # Entertainment
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    async with _client() as http:
        access = await _access_token(http, client_file)
        start = await http.post(
            UPLOAD_URL, params={"uploadType": "resumable", "part": "snippet,status"},
            json=meta,
            headers={"Authorization": f"Bearer {access}", "X-Upload-Content-Type": "video/mp4",
                     "X-Upload-Content-Length": str(size)},
        )
        _json(start, "YouTube không nhận yêu cầu tải lên", allow_empty=True)
        session = start.headers.get("location")
        if not session:
            raise YouTubeError("YouTube không trả địa chỉ tải lên.")

        async def body() -> AsyncIterator[bytes]:
            sent = 0
            with video.open("rb") as handle:
                while chunk := handle.read(CHUNK):
                    sent += len(chunk)
                    if progress is not None:
                        progress(sent / size * 100)
                    yield chunk

        reply = await http.put(session, content=body(), headers={
            "Authorization": f"Bearer {access}", "Content-Type": "video/mp4",
            "Content-Length": str(size),
        })  # fmt: skip
        data = _json(reply, "Tải video lên YouTube thất bại")
    video_id = data.get("id")
    if not video_id:
        raise YouTubeError("YouTube không trả mã video.")
    return f"https://youtube.com/shorts/{video_id}"


def _json(reply: httpx.Response, what: str, *, allow_empty: bool = False) -> dict[str, Any]:
    try:
        data = reply.json() if reply.content else {}
    except ValueError:
        data = {}
    if reply.status_code >= 400:
        error = data.get("error")
        detail = ""
        if isinstance(error, dict):
            detail = str(error.get("message") or "")
            reasons = {e.get("reason") for e in error.get("errors") or [] if isinstance(e, dict)}
            if "quotaExceeded" in reasons or "uploadLimitExceeded" in reasons:
                detail = "Hết hạn mức tải lên hôm nay của YouTube API (khoảng 6 video/ngày)."
        elif error:
            detail = f"{error} {data.get('error_description', '')}".strip()
        raise YouTubeError(f"{what} ({reply.status_code}): {detail or reply.text[:200]}")
    if not data and not allow_empty:
        raise YouTubeError(f"{what}: trả về rỗng.")
    return data if isinstance(data, dict) else {}
