"""Opening the studio to other devices (bind 0.0.0.0): an access key for every request that
does not come from this computer. The key lives in data/access_key.txt; a device opens the
LAN link once (…/?key=…) and keeps it in a cookie."""

from __future__ import annotations

import hmac
import ipaddress
import secrets
import socket

from studio.paths import DATA

KEY_FILE = DATA / "access_key.txt"
COOKIE = "vs_key"
state: dict[str, object] = {"host": "127.0.0.1", "port": 8765}


def access_key() -> str:
    try:
        key = KEY_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        key = ""
    if len(key) < 12:
        key = secrets.token_urlsafe(12)
        KEY_FILE.write_text(key, encoding="utf-8")
    return key


def is_local(client: str | None) -> bool:
    if not client:
        return False
    try:
        return ipaddress.ip_address(client.split("%")[0]).is_loopback
    except ValueError:
        return client == "localhost"


def key_ok(given: str | None) -> bool:
    return bool(given) and hmac.compare_digest(str(given), access_key())


def exposed() -> bool:
    return not is_local(str(state["host"])) and state["host"] != "localhost"


def addresses() -> list[str]:
    """This computer's IPv4 addresses on the local network."""
    found: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(str(info[4][0]))
    except OSError:
        pass
    try:  # the address of the default route
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))
            found.add(probe.getsockname()[0])
    except OSError:
        pass
    return sorted(ip for ip in found if not ipaddress.ip_address(ip).is_loopback)


def urls() -> list[str]:
    """Links other devices can open (with the key), when the server is exposed."""
    if not exposed():
        return []
    host = str(state["host"])
    hosts = addresses() if host in ("0.0.0.0", "::") else [host]  # noqa: S104
    key = access_key()
    return [f"http://{ip}:{state['port']}/?key={key}" for ip in hosts]
