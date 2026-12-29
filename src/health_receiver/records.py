"""What both input formats are turned into before they are stored."""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .config import zone

DEFAULT_USER = "5ea4d000-0000-4000-8000-000000000001"       # Puls Sync Protocol v1, section 2.2
DEMO_USER = "de000000-0000-4000-8000-000000000001"           # whose rows the fake phone writes

SUMS = ("steps", "distance_m", "active_energy_kcal", "flights")             # added up over a day
READINGS = ("heart_rate", "resting_heart_rate", "hrv_ms", "weight_kg")      # measured at a moment
METRICS = SUMS + READINGS
STAGES = ("in_bed", "asleep", "awake", "core", "deep", "rem")               # HKCategoryValueSleepAnalysis 0 to 5

OLDEST = 0                          # 1970: anything outside these years isn't a real reading
NEWEST = 4102444800000              # 2100
LONGEST_SLEEP_SAMPLE = 24 * 3600_000


class BadInput(ValueError):
    """Malformed input: HTTP 400. The message names the line and field, never the value."""


@dataclass
class Batch:
    """One upload. `replace`: a record sent again with the same id takes the new values (the simple format);
    otherwise the first one stays, because a HealthKit sample never changes."""
    user: str
    exported_at: float
    tz: str
    replace: bool = False
    samples: list[dict] = field(default_factory=list)
    workouts: list[dict] = field(default_factory=list)
    buckets: list[dict] = field(default_factory=list)
    deletes: list[str] = field(default_factory=list)
    ignored: Counter = field(default_factory=Counter)


def number(value) -> float | None:
    """A finite JSON number (not true/false), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None
    return value if math.isfinite(value) else None


def text(value, limit: int = 100) -> str:
    """A string safe to store: bounded, no control characters, no broken Unicode."""
    if not isinstance(value, str):
        return ""
    value = value[:limit].encode("utf-8", "replace").decode("utf-8")
    return re.sub(r"[\x00-\x1f\x7f]", " ", value).strip()


def in_range(ms: float) -> bool:
    return OLDEST < ms < NEWEST


def local(ms: float, tz: str) -> datetime:
    return datetime.fromtimestamp(ms / 1000, zone(tz) or timezone.utc)


def day_of(ms: float, tz: str) -> str:
    """The calendar date at that instant, where the phone was."""
    return local(ms, tz).date().isoformat()
