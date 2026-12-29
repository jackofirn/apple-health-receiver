"""Reads the receiver's own simple JSON format, for scripts and other senders. Described in docs/FORMATS.md."""
from __future__ import annotations

import time
import uuid
from datetime import date, datetime

from .config import zone
from .records import (LONGEST_SLEEP_SAMPLE, METRICS, STAGES, SUMS, BadInput, Batch, day_of, in_range, number, text)

MAX_RECORDS = 50_000


def _id(user: str, given: str) -> str:
    """The sender's id as a UUID of its own family, so it can never collide with a HealthKit one."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"apple-health-receiver:{user}:{given}"))


def _given_id(value, where: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 200:
        raise BadInput(f"{where} must be a string of 1 to 200 characters")
    return "id:" + value.encode("utf-8", "replace").decode()


def _instant(value, tz: str, where: str) -> int:
    """ISO 8601. With an offset (or Z) that offset counts; without one it's local time in `tz`."""
    try:
        if not isinstance(value, str):
            raise ValueError
        when = datetime.fromisoformat(value[:-1] + "+00:00" if value[-1:] in "Zz" and value else value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=zone(tz))
        ms = round(when.timestamp() * 1000)
    except (ValueError, OverflowError, OSError):
        raise BadInput(f"{where} isn't an ISO 8601 time such as 2026-01-05T23:10:00+01:00") from None
    if not in_range(ms):
        raise BadInput(f"{where} is out of range")
    return ms


def _positive(r: dict, key: str, where: str, required: bool = True) -> float | None:
    if r.get(key) is None and not required:
        return None
    value = number(r.get(key))
    if value is None or value < 0:
        raise BadInput(f"{where}.{key} must be a number, 0 or more")
    return value


def read(data, user: str, default_tz: str) -> Batch:
    if not isinstance(data, dict) or not isinstance(data.get("records", []), list) \
            or not isinstance(data.get("delete", []), list):
        raise BadInput('expected {"records": [...], "delete": [...]}')
    records, delete = data.get("records", []), data.get("delete", [])
    if len(records) + len(delete) > MAX_RECORDS:
        raise BadInput(f"at most {MAX_RECORDS} records in one request")
    tz = data.get("timezone") or default_tz
    if not isinstance(tz, str) or not zone(tz):
        raise BadInput("timezone isn't an IANA name such as Europe/Berlin")
    out = Batch(user=user, exported_at=time.time() * 1000, tz=tz, replace=True)
    out.deletes = [_id(user, _given_id(d, f"delete[{i}]")) for i, d in enumerate(delete)]
    for i, r in enumerate(records):
        where = f"records[{i}]"
        if not isinstance(r, dict):
            raise BadInput(f"{where} isn't an object")
        _record(out, r, where)
    return out


def _record(out: Batch, r: dict, where: str) -> None:
    kind = r.get("type")
    if kind == "daily_total":
        metric = r.get("metric")
        if not isinstance(metric, str) or metric not in SUMS:
            raise BadInput(f"{where}.metric must be one of {', '.join(SUMS)}")
        try:
            day = date.fromisoformat(r.get("day"))
            start = round(datetime(day.year, day.month, day.day, tzinfo=zone(out.tz)).timestamp() * 1000)
        except (TypeError, ValueError, OverflowError, OSError):
            raise BadInput(f"{where}.day must be a date such as 2026-01-05") from None
        if not in_range(start):
            raise BadInput(f"{where}.day is out of range")
        out.buckets.append({"metric": metric, "func": "sum", "per": 1, "unit": "day", "device": "all", "start": start,
                            "day": day.isoformat(), "tz": out.tz, "value": _positive(r, "value", where)})
        return
    if not isinstance(kind, str) or kind not in (*METRICS, "sleep", "workout"):
        raise BadInput(f"{where}.type must be sleep, workout, daily_total or one of {', '.join(METRICS)}")
    start = _instant(r.get("start"), out.tz, f"{where}.start")
    end = _instant(r["end"], out.tz, f"{where}.end") if r.get("end") else start
    if end < start:
        raise BadInput(f"{where}.end is before its start")
    source, stage = text(r.get("source")), r.get("stage", "asleep")
    if kind == "sleep" and not (isinstance(stage, str) and stage in STAGES):
        raise BadInput(f"{where}.stage must be one of {', '.join(STAGES)}")
    if kind == "sleep" and not 0 < end - start <= LONGEST_SLEEP_SAMPLE:
        raise BadInput(f"{where} must last more than 0 and at most 24 hours")
    # Without an id, the same type, times, stage and source is the same record.
    given = _given_id(r["id"], f"{where}.id") if r.get("id") is not None \
        else f"auto:{kind}:{start}:{end}:{source}:{stage if kind == 'sleep' else ''}"
    row = {"uid": _id(out.user, given), "start": start, "end": end, "tz": out.tz, "day": day_of(start, out.tz),
           "source": source, "source_id": f"simple|{source}"}
    if kind == "workout":
        duration = _positive(r, "duration_s", where, required=False)
        out.workouts.append({**row, "activity": text(r.get("activity"), 60) or "workout",
                             "duration_s": (end - start) / 1000 if duration is None else duration,
                             "energy_kcal": _positive(r, "energy_kcal", where, required=False),
                             "distance_m": _positive(r, "distance_m", where, required=False),
                             "avg_heart_rate": _positive(r, "avg_heart_rate", where, required=False)})
    else:
        out.samples.append({**row, "metric": kind, "stage": stage if kind == "sleep" else None,
                            "value": None if kind == "sleep" else _positive(r, "value", where)})
