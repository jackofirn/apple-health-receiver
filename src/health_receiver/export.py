"""CSV and JSON exports, written piece by piece so years of data don't have to fit in memory."""
from __future__ import annotations

import csv
import io
import json
import time
from collections.abc import Iterator
from datetime import date
from pathlib import Path

from . import sleep, store
from .records import METRICS, local

KINDS = {
    "sleep": "nights and naps, worked out from the samples",
    "sleep-samples": "the raw sleep samples",
    "daily": "one row a day: steps, distance, energy, flights, heart rate",
    "samples": "every other raw sample (heart rate, steps...)",
    "workouts": "workouts",
}
DAILY_COLUMNS = ("steps", "distance_m", "active_energy_kcal", "flights", "heart_rate_min", "heart_rate_avg",
                 "heart_rate_max", "resting_heart_rate", "hrv_ms", "weight_kg")
COLUMNS = {
    "sleep": ("day", "kind", "start", "end", "timezone", "asleep_min", "in_bed_min", "awake_min", "core_min", "deep_min",
              "rem_min", "unspecified_min", "basis", "sources"),
    "sleep-samples": ("start", "end", "timezone", "stage", "source"),
    "daily": ("day", *DAILY_COLUMNS),
    "samples": ("metric", "start", "end", "timezone", "value", "source"),
    "workouts": ("activity", "start", "end", "timezone", "duration_s", "energy_kcal", "distance_m", "avg_heart_rate",
                 "source"),
}


def _iso(ms: float, tz: str) -> str:
    return local(ms, tz).isoformat(timespec="seconds")


def rows(con, user: str, kind: str) -> Iterator[tuple]:
    if kind == "sleep":
        found = store.sleep_samples(con, user, 0, 1e15)
        for day, d in sorted(sleep.nights(found, time.time() * 1000).items()):
            for s in sorted(([d["night"]] if d["night"] else []) + d["naps"], key=lambda s: s.start):
                m, known = s.minutes, s.basis == "stages"
                yield (day.isoformat(), "nap" if s.nap else "night", s.bed.isoformat(timespec="seconds"),
                       s.wake.isoformat(timespec="seconds"), s.segments[-1].tz, s.asleep_min,
                       s.span_min if s.basis == "in_bed" else None, m["awake"] if known else None,
                       *(m[k] if known else None for k in ("core", "deep", "rem")),
                       m["asleep"] if s.basis != "in_bed" else None, s.basis, "; ".join(s.sources))
    elif kind == "daily":
        span = store.extent(con, user)
        for day, d in sorted(store.daily(con, user, *span).items()) if span else ():
            yield (day, *(round(d[c], 2) if c in d else None for c in DAILY_COLUMNS))
    elif kind == "workouts":
        for w in con.execute("SELECT * FROM workouts WHERE user = ? ORDER BY start", (user,)):
            yield (w["activity"], _iso(w["start"], w["tz"]), _iso(w["end"], w["tz"]), w["tz"], round(w["duration_s"]),
                   w["energy_kcal"], w["distance_m"], w["avg_heart_rate"], w["source"])
    else:
        for metric in ("sleep",) if kind == "sleep-samples" else METRICS:
            for s in con.execute("SELECT * FROM samples WHERE user = ? AND metric = ? ORDER BY start", (user, metric)):
                times = (_iso(s["start"], s["tz"]), _iso(s["end"], s["tz"]), s["tz"])
                yield (*times, s["stage"], s["source"]) if metric == "sleep" else (metric, *times, s["value"], s["source"])


def _safe(value):
    """A spreadsheet runs text that starts with = + - @ as a formula, and source names come from outside."""
    return "'" + value if isinstance(value, str) and value[:1] in ("=", "+", "-", "@") else value


def stream(db: Path, user: str, kind: str, fmt: str) -> Iterator[str]:
    with store.opened(db) as con:
        columns, buf = COLUMNS[kind], io.StringIO()
        if fmt == "csv":
            out = csv.writer(buf)
            out.writerow(columns)
            for row in rows(con, user, kind):
                out.writerow([_safe(v) for v in row])
                if buf.tell() > 60_000:
                    yield buf.getvalue()
                    buf.seek(0)
                    buf.truncate()
            yield buf.getvalue()
            return
        buf.write("[")
        for i, row in enumerate(rows(con, user, kind)):
            buf.write((",\n" if i else "\n") + json.dumps(dict(zip(columns, row)), ensure_ascii=False))
            if buf.tell() > 60_000:
                yield buf.getvalue()
                buf.seek(0)
                buf.truncate()
        buf.write("\n]\n")
        yield buf.getvalue()


def today() -> str:
    return date.today().isoformat()
