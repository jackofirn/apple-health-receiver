"""Settings, read from environment variables (or a `.env` file in the current folder)."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import tzlocal

MIN_TOKEN = 24


class ConfigError(Exception):
    """A setting has a value that can't be used."""


@dataclass(frozen=True)
class Config:
    db: Path
    token: str
    timezone: str = "UTC"           # used only when the sender doesn't name a zone
    units: str = "metric"
    max_body: int = 32 << 20        # bytes on the wire
    max_unzipped: int = 64 << 20    # bytes after gzip: a small body can inflate about 1000 times
    demo: bool = False              # made-up data, dashboard open without a login


@lru_cache(maxsize=256)
def zone(name: str) -> ZoneInfo | None:
    """The IANA zone called `name`, or None if there isn't one."""
    if not isinstance(name, str) or not name or len(name) > 100:
        return None
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):
        return None


def load_env_file(path: Path = Path(".env")) -> None:
    """KEY=value lines; variables that are already set win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, eq, value = line.strip().partition("=")
        if eq and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def data_dir() -> Path:
    folder = Path(os.environ.get("AHR_DATA_DIR") or Path.home() / ".apple-health-receiver").expanduser()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder


def read_token(folder: Path, rotate: bool = False) -> str:
    """AHR_TOKEN if set, else the one in `<data dir>/token`, made on first use."""
    if token := os.environ.get("AHR_TOKEN", "").strip():
        if rotate:
            raise ConfigError("AHR_TOKEN is set, so change it there")
        if len(token) < MIN_TOKEN or not token.isascii():
            raise ConfigError(f"AHR_TOKEN must be at least {MIN_TOKEN} plain characters; leave it empty to have one made")
        return token
    path = folder / "token"
    if rotate or not path.exists():
        path.write_text(secrets.token_urlsafe(32), encoding="ascii")
        path.chmod(0o600)
    token = path.read_text(encoding="ascii").strip()
    if len(token) < MIN_TOKEN:
        raise ConfigError(f"{path} is empty or too short; run `health-receiver token --rotate`")
    return token


def _megabytes(name: str, default: int) -> int:
    text = os.environ.get(name) or str(default)
    if not text.isdigit() or not 1 <= int(text) <= 512:
        raise ConfigError(f"{name} must be a whole number of megabytes from 1 to 512")
    return int(text) << 20


def local_zone() -> str:
    try:
        name = tzlocal.get_localzone_name()
    except Exception:               # an unusual system setup: UTC is at least predictable
        name = None
    return name if name and zone(name) else "UTC"


def load() -> Config:
    folder = data_dir()
    tz = os.environ.get("AHR_TIMEZONE") or local_zone()
    if not zone(tz):
        raise ConfigError(f"AHR_TIMEZONE={tz!r} isn't an IANA time zone such as Europe/Berlin")
    units = (os.environ.get("AHR_UNITS") or "metric").lower()
    if units not in ("metric", "imperial"):
        raise ConfigError("AHR_UNITS must be metric or imperial")
    return Config(db=folder / "health.db", token=read_token(folder), timezone=tz, units=units,
                  max_body=_megabytes("AHR_MAX_BODY_MB", 32), max_unzipped=_megabytes("AHR_MAX_UNZIPPED_MB", 64))
