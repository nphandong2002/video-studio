"""Shared library on Nextcloud (WebDAV, app password).

Remote layout under ``<root>`` (default "VideoStudio"):
    backgrounds/  memes/  bgm/   shared assets, mirrored into data/cloud/<kind>/
    output/                      rendered videos (optional upload)

Sync is additive both ways: new remote files are downloaded, new local files (in the
configured asset folders) are uploaded; nothing is ever deleted on either side.
"""

from __future__ import annotations

import asyncio
import logging
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import httpx

from studio.paths import DATA, resolve
from studio.settings import Settings

log = logging.getLogger(__name__)
MIRROR = DATA / "cloud"
DAV = "{DAV:}"
KINDS = ("backgrounds", "memes", "bgm")
PROPFIND_BODY = (
    '<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop>'
    "<d:getcontentlength/><d:getlastmodified/><d:resourcetype/>"
    "</d:prop></d:propfind>"
)


class CloudError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True, slots=True)
class RemoteFile:
    name: str
    size: int
    modified: float


def kind_folder_setting(kind: str) -> str:
    return {"backgrounds": "bg_folder", "memes": "meme_folder", "bgm": "bgm_folder"}[kind]


def mirror_dir(kind: str) -> Path:
    path = MIRROR / kind
    path.mkdir(parents=True, exist_ok=True)
    return path


def configured(cfg: Settings) -> bool:
    return bool(cfg.nc_enabled and cfg.nc_url and cfg.nc_user and cfg.nc_password)


class Nextcloud:
    def __init__(self, cfg: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not (cfg.nc_url and cfg.nc_user and cfg.nc_password):
            raise CloudError("Chưa nhập đủ địa chỉ, tên đăng nhập và app password Nextcloud.")
        base = cfg.nc_url.strip().rstrip("/")
        if not base.startswith(("http://", "https://")):
            base = "https://" + base
        self.base = f"{base}/remote.php/dav/files/{quote(cfg.nc_user.strip())}/"
        self.root = cfg.nc_root.strip().strip("/") or "VideoStudio"
        self.client = httpx.AsyncClient(
            auth=(cfg.nc_user.strip(), cfg.nc_password),
            timeout=httpx.Timeout(30.0, read=300.0, write=300.0),
            follow_redirects=True,
            transport=transport,
            headers={"OCS-APIRequest": "true"},
        )

    async def __aenter__(self) -> Nextcloud:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.client.aclose()

    def url(self, *parts: str) -> str:
        path = "/".join(quote(p) for p in [*self.root.split("/"), *parts] if p)
        return self.base + path

    async def _request(self, method: str, url: str, **kwargs: object) -> httpx.Response:
        try:
            response = await self.client.request(method, url, **kwargs)  # type: ignore[arg-type]
        except httpx.HTTPError as exc:
            raise CloudError(f"Không kết nối được Nextcloud ({type(exc).__name__}).") from exc
        if response.status_code == 401:
            raise CloudError("Nextcloud từ chối đăng nhập: kiểm tra tên đăng nhập / app password.")
        return response

    async def check(self) -> str:
        """Log in and make sure the folders exist; return the remote root path."""
        response = await self._request(
            "PROPFIND", self.base, headers={"Depth": "0"}, content=PROPFIND_BODY
        )
        if response.status_code not in (200, 207):
            raise CloudError(f"Nextcloud trả lỗi {response.status_code} khi kiểm tra tài khoản.")
        await self.ensure_folders()
        return "/" + self.root

    async def ensure_folders(self) -> None:
        parts = self.root.split("/")
        for depth in range(1, len(parts) + 1):
            await self._mkcol(self.base + "/".join(quote(p) for p in parts[:depth]))
        for kind in (*KINDS, "output"):
            await self._mkcol(self.url(kind))

    async def _mkcol(self, url: str) -> None:
        response = await self._request("MKCOL", url)
        # 201 created, 405 already exists
        if response.status_code not in (201, 405):
            raise CloudError(f"Không tạo được thư mục trên Nextcloud ({response.status_code}).")

    async def list(self, kind: str) -> list[RemoteFile]:
        url = self.url(kind) + "/"
        response = await self._request(
            "PROPFIND", url, headers={"Depth": "1"}, content=PROPFIND_BODY
        )
        if response.status_code == 404:
            return []
        if response.status_code != 207:
            raise CloudError(f"Không đọc được thư mục {kind} ({response.status_code}).")
        own = unquote(urlsplit(url).path).rstrip("/")
        files: list[RemoteFile] = []
        for item in ET.fromstring(response.content).iter(f"{DAV}response"):
            href = unquote(item.findtext(f"{DAV}href") or "")
            path = urlsplit(href).path.rstrip("/")
            if not path or path == own:
                continue
            prop = item.find(f".//{DAV}prop")
            if prop is None or prop.find(f"{DAV}resourcetype/{DAV}collection") is not None:
                continue
            size = int(prop.findtext(f"{DAV}getcontentlength") or 0)
            stamp = prop.findtext(f"{DAV}getlastmodified")
            modified = parsedate_to_datetime(stamp).timestamp() if stamp else 0.0
            files.append(RemoteFile(path.rsplit("/", 1)[-1], size, modified))
        return sorted(files, key=lambda f: f.name.lower())

    async def download(self, kind: str, name: str, target: Path) -> None:
        partial = target.with_name(f".{target.name}.part")
        try:
            async with self.client.stream("GET", self.url(kind, name)) as response:
                if response.status_code != 200:
                    raise CloudError(f"Tải {name} lỗi ({response.status_code}).")
                with partial.open("wb") as out:
                    async for chunk in response.aiter_bytes(1 << 20):
                        out.write(chunk)
            partial.replace(target)
        except httpx.HTTPError as exc:
            raise CloudError(f"Tải {name} lỗi ({type(exc).__name__}).") from exc
        finally:
            partial.unlink(missing_ok=True)

    async def upload(self, kind: str, source: Path) -> None:
        async def body():  # type: ignore[no-untyped-def]
            with source.open("rb") as handle:
                while chunk := handle.read(1 << 20):
                    yield chunk

        response = await self._request(
            "PUT", self.url(kind, source.name), content=body(),
            headers={"Content-Length": str(source.stat().st_size)},
        )  # fmt: skip
        if response.status_code not in (200, 201, 204):
            raise CloudError(f"Tải lên {source.name} lỗi ({response.status_code}).")


@dataclass
class SyncReport:
    downloaded: int = 0
    uploaded: int = 0
    failed: int = 0
    remote: dict[str, int] | None = None


def suffixes(kind: str) -> tuple[str, ...]:
    from studio import backgrounds

    if kind == "backgrounds":
        return backgrounds.VIDEO_SUFFIXES
    if kind == "memes":
        return (*backgrounds.VIDEO_SUFFIXES, ".gif", ".png", ".webp")
    return backgrounds.AUDIO_SUFFIXES


_sync_lock = asyncio.Lock()


async def sync(
    cfg: Settings,
    log_line: Callable[[str, float | None], None],
    *,
    upload: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SyncReport:
    """Download new shared files into the mirror, upload new local assets."""
    from studio import backgrounds

    report = SyncReport(remote={})
    async with _sync_lock, Nextcloud(cfg, transport) as cloud:
        log_line(f"Đang kết nối Nextcloud ({cloud.base.split('/remote.php')[0]})...", 2)
        await cloud.check()
        for step, kind in enumerate(KINDS):
            remote = [f for f in await cloud.list(kind)
                      if f.name.lower().endswith(suffixes(kind))]
            report.remote[kind] = len(remote)  # type: ignore[index]
            mirror = mirror_dir(kind)
            names = {f.name for f in remote}
            local = backgrounds.files_in(resolve(getattr(cfg, kind_folder_setting(kind))),
                                         suffixes(kind))
            # Already on this computer (in the mirror or the local assets folder)?
            have = {p.name: p.stat().st_size for p in local}
            have.update({p.name: p.stat().st_size
                         for p in backgrounds.files_in(mirror, suffixes(kind))})
            todo = [f for f in remote if have.get(f.name) != f.size]
            for number, item in enumerate(todo, 1):
                percent = (step + number / max(1, len(todo)) * 0.6) / len(KINDS) * 100
                log_line(f"Tải về {kind}/{item.name} ({item.size / 1e6:.1f} MB)...", percent)
                try:
                    await cloud.download(kind, item.name, mirror / item.name)
                    report.downloaded += 1
                except CloudError as exc:
                    report.failed += 1
                    log_line(exc.message, None)
            if not upload:
                continue
            new =[p for p in local if p.name not in names]
            for number, path in enumerate(new, 1):
                percent = (step + 0.6 + number / max(1, len(new)) * 0.4) / len(KINDS) * 100
                log_line(f"Tải lên {kind}/{path.name} ({path.stat().st_size / 1e6:.1f} MB)...",
                         percent)
                try:
                    await cloud.upload(kind, path)
                    report.uploaded += 1
                    report.remote[kind] += 1  # type: ignore[index]
                except CloudError as exc:
                    report.failed += 1
                    log_line(exc.message, None)
    return report


async def upload_output(cfg: Settings, video: Path,
                        transport: httpx.AsyncBaseTransport | None = None) -> str:
    async with Nextcloud(cfg, transport) as cloud:
        await cloud._mkcol(cloud.url("output"))
        await cloud.upload("output", video)
        return f"/{cloud.root}/output/{video.name}"


def library(cfg: Settings, kind: str) -> list[Path]:
    """Files of one kind: the local folder plus the Nextcloud mirror (by file name)."""
    from studio import backgrounds

    wanted = suffixes(kind)
    items = {p.name: p for p in backgrounds.files_in(
        resolve(getattr(cfg, kind_folder_setting(kind))), wanted)}
    if cfg.nc_enabled:
        for path in backgrounds.files_in(mirror_dir(kind), wanted):
            items.setdefault(path.name, path)
    return sorted(items.values(), key=lambda p: p.name.lower())
