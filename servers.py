"""Which AutoCAM servers this runner polls, in priority order.

Kept free of Fusion (adsk) imports so it can be unit-tested with plain Python.

.env format (the original single-server form still works):

    NAME=MIT                       # optional label for logs
    BASE_URL=https://autocam.example.edu
    API_KEY=...

    NAME_2=Robotics
    BASE_URL_2=https://cam.example.org
    API_KEY_2=...

Server 1 is polled first on every cycle, then 2, and so on, so lower numbers win.
"""
import re
from dataclasses import dataclass
from typing import Dict, List
from urllib.parse import urlparse

DEFAULT_BASE_URL = "http://localhost:3000"
_LINE_RE = re.compile(r"^\s*(?P<key>[A-Z_]+?)(?:_(?P<index>\d+))?\s*=\s*(?P<value>.*?)\s*$")
_FIELDS = ("NAME", "BASE_URL", "API_KEY")


@dataclass(frozen=True)
class Server:
    name: str
    base_url: str
    api_key: str


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1].strip()
    return value


def parse_servers(env_text: str) -> List[Server]:
    """Servers from .env text, ordered by their number; entries without a key are skipped."""
    entries: Dict[int, Dict[str, str]] = {}
    for raw_line in env_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _LINE_RE.match(line)
        if not match or match.group("key") not in _FIELDS:
            continue
        index = int(match.group("index") or 1)
        entries.setdefault(index, {})[match.group("key")] = _unquote(match.group("value"))

    servers = []
    for index in sorted(entries):
        fields = entries[index]
        api_key = fields.get("API_KEY", "")
        if not api_key:
            continue
        base_url = (fields.get("BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        name = fields.get("NAME") or urlparse(base_url).netloc or base_url
        servers.append(Server(name=name, base_url=base_url, api_key=api_key))
    return servers
