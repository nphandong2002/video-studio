"""Nextcloud sync against an in-memory WebDAV server (httpx.MockTransport)."""

from __future__ import annotations

import asyncio
from email.utils import formatdate
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import httpx
import pytest

from studio import cloud
from studio.settings import Settings

USER, PASSWORD = "alice", "app-pass-123"
PREFIX = f"/remote.php/dav/files/{USER}/"


class FakeDav:
    """Just enough of Nextcloud's WebDAV: PROPFIND, MKCOL, GET, PUT, basic auth."""

    def __init__(self) -> None:
        self.folders: set[str] = {""}
        self.files: dict[str, bytes] = {}

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") != httpx.BasicAuth(USER, PASSWORD)._auth_header:
            return httpx.Response(401)
        path = unquote(urlsplit(str(request.url)).path)
        assert path.startswith(PREFIX)
        rel = path[len(PREFIX):].strip("/")
        if request.method == "MKCOL":
            if rel in self.folders:
                return httpx.Response(405)
            assert rel.rsplit("/", 1)[0] in self.folders or "/" not in rel
            self.folders.add(rel)
            return httpx.Response(201)
        if request.method == "PUT":
            self.files[rel] = await request.aread()
            return httpx.Response(201)
        if request.method == "GET":
            return httpx.Response(200, content=self.files[rel]) if rel in self.files else httpx.Response(404)
        if request.method == "PROPFIND":
            if rel not in self.folders:
                return httpx.Response(404)
            entries = [self._entry(rel, folder=True)]
            if request.headers.get("depth") == "1":
                for name in sorted(self.folders):
                    if name and name.rsplit("/", 1)[0] == rel and name != rel and "/" in name:
                        entries.append(self._entry(name, folder=True))
                for name in sorted(self.files):
                    if name.rsplit("/", 1)[0] == rel:
                        entries.append(self._entry(name, folder=False))
            body = '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">' + "".join(entries) + "</d:multistatus>"
            return httpx.Response(207, content=body.encode())
        return httpx.Response(405)

    def _entry(self, rel: str, *, folder: bool) -> str:
        href = PREFIX + quote(rel) + ("/" if folder else "")
        if folder:
            props = "<d:resourcetype><d:collection/></d:resourcetype>"
        else:
            props = (f"<d:resourcetype/><d:getcontentlength>{len(self.files[rel])}</d:getcontentlength>"
                     f"<d:getlastmodified>{formatdate(usegmt=True)}</d:getlastmodified>")
        return f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{props}</d:prop></d:propstat></d:response>"


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[FakeDav, Settings, Path]:
    monkeypatch.setattr(cloud, "MIRROR", tmp_path / "mirror")
    local = tmp_path / "assets"
    for kind in ("bg", "memes", "bgm"):
        (local / kind).mkdir(parents=True)
    cfg = Settings(nc_enabled=True, nc_url="nextcloud.test", nc_user=USER, nc_password=PASSWORD,
                   nc_root="Shared/VideoStudio", bg_folder=str(local / "bg"),
                   meme_folder=str(local / "memes"), bgm_folder=str(local / "bgm"))
    return FakeDav(), cfg, local


def test_sync_downloads_and_uploads_without_deleting(setup) -> None:  # type: ignore[no-untyped-def]
    dav, cfg, local = setup
    dav.folders |= {"Shared", "Shared/VideoStudio", "Shared/VideoStudio/bgm"}
    dav.files["Shared/VideoStudio/bgm/chill song.mp3"] = b"music-bytes"
    dav.files["Shared/VideoStudio/bgm/notes.txt"] = b"ignored"
    (local / "memes" / "cười.gif").write_bytes(b"gif-bytes")
    (local / "bg" / "minecraft.mp4").write_bytes(b"video-bytes")

    lines: list[str] = []
    report = asyncio.run(cloud.sync(cfg, lambda m, p: lines.append(m), transport=dav.transport()))

    assert (report.downloaded, report.uploaded, report.failed) == (1, 2, 0)
    assert (cloud.mirror_dir("bgm") / "chill song.mp3").read_bytes() == b"music-bytes"
    assert not (cloud.mirror_dir("bgm") / "notes.txt").exists()
    assert dav.files["Shared/VideoStudio/memes/cười.gif"] == b"gif-bytes"
    assert dav.files["Shared/VideoStudio/backgrounds/minecraft.mp4"] == b"video-bytes"
    assert "Shared/VideoStudio/output" in dav.folders
    # The render library now sees local + shared files.
    assert [p.name for p in cloud.library(cfg, "bgm")] == ["chill song.mp3"]
    assert [p.name for p in cloud.library(cfg, "backgrounds")] == ["minecraft.mp4"]

    # Second run: nothing new either way.
    again = asyncio.run(cloud.sync(cfg, lambda m, p: None, transport=dav.transport()))
    assert (again.downloaded, again.uploaded) == (0, 0)
    assert again.remote == {"backgrounds": 1, "memes": 1, "bgm": 1}


def test_wrong_password_is_reported(setup) -> None:  # type: ignore[no-untyped-def]
    dav, cfg, _ = setup
    bad = cfg.model_copy(update={"nc_password": "wrong"})
    with pytest.raises(cloud.CloudError, match="app password"):
        asyncio.run(cloud.sync(bad, lambda m, p: None, transport=dav.transport()))


def test_upload_output(setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    dav, cfg, _ = setup
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"mp4")
    asyncio.run(cloud.Nextcloud(cfg, dav.transport()).ensure_folders())
    remote = asyncio.run(cloud.upload_output(cfg, video, transport=dav.transport()))
    assert remote == "/Shared/VideoStudio/output/clip.mp4"
    assert dav.files["Shared/VideoStudio/output/clip.mp4"] == b"mp4"


def test_password_never_sent_to_ui() -> None:
    cfg = Settings(nc_password="secret")
    data = cfg.public()
    assert data["nc_password"] == "" and data["nc_has_password"] is True
