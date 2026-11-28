"""Social posting: captions, login detection, YouTube API upload (mocked HTTP)."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx
import pytest

from studio import youtube
from studio.poster import logged_in
from studio.social import default_caption


def test_default_caption_title_and_hashtags() -> None:
    title, caption = default_caption("Lượn Thờ rét\n\ncười nổ lờ  kkk", "#threads #fyp")
    assert title == "Lượn Thờ rét"
    assert caption == "Lượn Thờ rét\ncười nổ lờ kkk\n\n#threads #fyp"
    long = "chữ " * 80
    title, caption = default_caption(long, "")
    assert len(title) <= 90 and title.endswith("...")
    assert len(caption) <= 150
    assert default_caption("", "#a") == ("Video", "#a")


def test_shorts_title() -> None:
    assert youtube.shorts_title("Hài <b>quá</b>") == "Hài bquá/b #Shorts"
    assert youtube.shorts_title("x" * 120) == "x" * 100
    assert youtube.shorts_title("đã có #shorts") == "đã có #shorts"


def test_logged_in_reads_session_cookies() -> None:
    future = time.time() + 3600
    cookies = [
        {"domain": ".tiktok.com", "name": "sessionid", "value": "abc", "expires": future},
        {"domain": ".facebook.com", "name": "c_user", "value": "1", "expires": -1},
        {"domain": ".instagram.com", "name": "sessionid", "value": "x", "expires": 10},  # expired
        {"domain": ".youtube.com", "name": "VISITOR_INFO1_LIVE", "value": "y", "expires": future},
    ]
    status = logged_in(cookies)
    assert status == {"tiktok": True, "youtube": False, "facebook": True,
                      "instagram": False, "threads": False}


@pytest.fixture
def yt_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    secret = tmp_path / "client_secret.json"
    secret.write_text(json.dumps({"installed": {"client_id": "cid", "client_secret": "cs"}}))
    monkeypatch.setattr(youtube, "YOUTUBE_TOKEN", tmp_path / "token.json")
    return secret


def test_youtube_sign_in_and_upload(yt_env: Path, tmp_path: Path) -> None:
    video = tmp_path / "v.mp4"
    video.write_bytes(b"\0" * (youtube.CHUNK * 2 + 10))
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith(youtube.TOKEN_URL):
            form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
            if form["grant_type"] == "authorization_code":
                seen["verifier"] = form["code_verifier"]
                return httpx.Response(200, json={"access_token": "A1", "refresh_token": "R1",
                                                 "expires_in": 3600})
            return httpx.Response(200, json={"access_token": "A2", "expires_in": 3600})
        if "/channels" in url:
            return httpx.Response(200, json={"items": [{"snippet": {"title": "Kênh Test"}}]})
        if url.startswith(youtube.UPLOAD_URL) and request.method == "POST":
            seen["meta"] = json.loads(request.content)
            return httpx.Response(200, headers={"location": "https://upload.test/session"})
        if url == "https://upload.test/session":
            seen["size"] = len(request.read())
            return httpx.Response(200, json={"id": "abc123"})
        return httpx.Response(404)

    youtube.transport = httpx.MockTransport(handler)
    try:
        auth = youtube.auth_url(str(yt_env), "http://127.0.0.1:8765")
        assert "code_challenge_method=S256" in auth and "redirect_uri=http%3A%2F%2F127.0.0.1" in auth
        state = auth.split("state=")[1].split("&")[0]
        channel = asyncio.run(youtube.finish_sign_in("CODE", state))
        assert channel == "Kênh Test" and youtube.account() == "Kênh Test"
        percents: list[float] = []
        url = asyncio.run(youtube.upload(str(yt_env), video, "Tiêu đề", "Mô tả", "public",
                                         percents.append))
    finally:
        youtube.transport = None
    assert url == "https://youtube.com/shorts/abc123"
    assert seen["size"] == video.stat().st_size
    meta = seen["meta"]
    assert meta["snippet"]["title"] == "Tiêu đề #Shorts"  # type: ignore[index]
    assert meta["status"] == {"privacyStatus": "public", "selfDeclaredMadeForKids": False}  # type: ignore[index]
    assert percents[-1] == 100


def test_youtube_quota_error_is_readable(yt_env: Path) -> None:
    reply = httpx.Response(403, json={"error": {"message": "x", "errors": [{"reason": "quotaExceeded"}]}})
    with pytest.raises(youtube.YouTubeError, match="hạn mức"):
        youtube._json(reply, "Tải lên")


def test_bad_client_file(tmp_path: Path) -> None:
    bad = tmp_path / "x.json"
    bad.write_text('{"foo": 1}')
    with pytest.raises(youtube.YouTubeError, match="Desktop app"):
        youtube.load_client(str(bad))


def test_lan_access_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from studio import lan

    monkeypatch.setattr(lan, "KEY_FILE", tmp_path / "key.txt")
    key = lan.access_key()
    assert len(key) >= 12 and lan.access_key() == key
    assert lan.key_ok(key) and not lan.key_ok("wrong") and not lan.key_ok(None)
    assert lan.is_local("127.0.0.1") and lan.is_local("::1") and not lan.is_local("192.168.1.5")
    monkeypatch.setitem(lan.state, "host", "127.0.0.1")
    assert lan.urls() == []
    monkeypatch.setitem(lan.state, "host", "192.168.1.9")
    monkeypatch.setitem(lan.state, "port", 8765)
    assert lan.urls() == [f"http://192.168.1.9:8765/?key={key}"]
