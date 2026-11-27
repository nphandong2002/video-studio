"""Recognise links and read counters like "10,4K"."""

from __future__ import annotations

import re
from enum import StrEnum
from urllib.parse import urlsplit


class Platform(StrEnum):
    THREADS = "threads"
    FACEBOOK = "facebook"
    TIKTOK = "tiktok"
    MANUAL = "manual"  # screenshots sent by the admin


_HOSTS = {
    Platform.THREADS: ("threads.com", "threads.net"),
    Platform.FACEBOOK: ("facebook.com", "fb.com", "fb.watch"),
    Platform.TIKTOK: ("tiktok.com",),
}
_URL = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


def find_url(text: str) -> str | None:
    match = _URL.search(text or "")
    return match.group(0).rstrip(".,;:!?)]}") if match else None


def platform_of(url: str) -> Platform | None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return None
    host = (parts.hostname or "").lower()
    for platform, domains in _HOSTS.items():
        if any(host == d or host.endswith("." + d) for d in domains):
            return platform
    return None


def https(url: str) -> str:
    return "https://" + url[len("http://") :] if url.lower().startswith("http://") else url


_COUNT = re.compile(r"^\s*([0-9]+(?:[.,][0-9]+)?)\s*([KkMmBb]|N|Tr|Tỷ|tr|tỷ)?\s*$")
_MULTIPLIER = {"k": 1_000, "n": 1_000, "m": 1_000_000, "tr": 1_000_000, "b": 10**9, "tỷ": 10**9}


def parse_count(text: str | None) -> int | None:
    """ "1.234" -> 1234, "10,4K" -> 10400, "2,5 Tr" -> 2500000, "" -> None."""
    if not text:
        return None
    match = _COUNT.match(text)
    if not match:
        return None
    number, suffix = match.groups()
    if suffix is None:
        # Without a suffix a separator groups thousands: "1.234" / "1,234".
        return int(number.replace(".", "").replace(",", ""))
    value = float(number.replace(",", "."))
    return round(value * _MULTIPLIER[suffix.lower()])
