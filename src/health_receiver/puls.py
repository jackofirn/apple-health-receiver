"""Reads the Puls Sync Protocol v1, the format the PulsHealth iPhone app sends.

Specification: https://github.com/PulsHealth/pulshealth/tree/main/docs/protocol (section numbers below are its own).
One upload is gzip-compressed NDJSON: a header line that says how many lines of each type follow, then the lines.
This receiver checks the whole upload but keeps only sleep, activity, heart, weight and workout data. Everything else
(GPS routes, ECGs, medication, mood, profile...) is counted and dropped, never stored.
"""
from __future__ import annotations

import json
import re
import uuid
import zlib

from .config import zone
from .records import (LONGEST_SLEEP_SAMPLE, SUMS, STAGES, BadInput, Batch, day_of, in_range, number, text)

CAPABILITIES = {"protocolVersions": [1], "features": ["batches", "aggregates"], "server": "apple-health-receiver"}
UNSUPPORTED = {"error": "unsupported protocol version", "supportedVersions": [1]}       # 7.3: exactly this body

Q = "HKQuantityTypeIdentifier"
TYPES = {Q + "StepCount": "steps", Q + "DistanceWalkingRunning": "distance_m",
         Q + "ActiveEnergyBurned": "active_energy_kcal", Q + "FlightsClimbed": "flights",
         Q + "HeartRate": "heart_rate", Q + "RestingHeartRate": "resting_heart_rate",
         Q + "HeartRateVariabilitySDNN": "hrv_ms", Q + "BodyMass": "weight_kg"}
SLEEP = "HKCategoryTypeIdentifierSleepAnalysis"
ORDER = (("sample", "sampleCount"), ("deleted", "deletionCount"), ("route", "routeCount"), ("series", "seriesCount"),
         ("aggregate", "aggregateCount"), ("activitySummary", "activitySummaryCount"), ("profile", "profileCount"))
WRAPPERS = {name for name, _ in ORDER[1:]}
KINDS = {"quantity": None, "category": None, "workout": "workout", "heartbeatSeries": "heartbeats", "ecg": "ecg",
         "stateOfMind": "stateOfMind", "medicationDose": "medicationDose"}      # kind: the detail it must carry
FUNCS = {"sum", "average", "min", "max", "mostRecent", "duration"}
UNITS = {"minute", "hour", "day", "week", "month"}
DEVICES = {"all", "watch", "iphone"}
MAX_LINE = 4 << 20
MAX_LINES = 200_000
EARLIEST, LATEST = -62135596800000, 253402300799999                             # 3.4: outside is malformed


class Unsupported(BadInput):
    """Another protocol version."""


class TooBig(ValueError):
    """Over a size limit: HTTP 413."""


def unpack(body: bytes, encoding: str, limit: int) -> bytes:
    """The plain bytes, without ever inflating more than `limit` of them."""
    encoding = encoding.strip().lower()
    if encoding == "gzip":
        try:
            unzip = zlib.decompressobj(16 + zlib.MAX_WBITS)
            raw = unzip.decompress(body, limit + 1)
        except zlib.error:
            raise BadInput("the body isn't valid gzip") from None
        if len(raw) <= limit and (not unzip.eof or unzip.unused_data):
            raise BadInput("the gzip body is cut short or has extra data after it")
    elif encoding in ("", "identity"):
        raw = body
    else:
        raise BadInput("unsupported Content-Encoding (use gzip or none)")
    if len(raw) > limit:
        raise TooBig(f"the upload is over {limit >> 20} MB unzipped")
    return raw


def _no_constant(_):
    raise ValueError("NaN and Infinity aren't JSON")


def parse_json(raw: bytes, where: str):
    try:
        return json.loads(raw.decode("utf-8"), parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise BadInput(f"{where} isn't valid JSON") from None


def _uuid(value, where: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value):
        raise BadInput(f"{where} isn't a UUID")
    return str(uuid.UUID(value))                # lower case: ids are compared without regard to case (3.4)


def user_id(header: str | None, default: str) -> str:
    return _uuid(header, "X-User-ID") if header else default


def _time(value, where: str) -> float:
    ms = number(value)
    if not ms:                                  # missing, not a number, or 0, which counts as absent
        raise BadInput(f"{where} is missing or isn't a number")
    if not EARLIEST <= ms <= LATEST:
        raise BadInput(f"{where} is out of range")
    return ms


def _name(value) -> str:
    """HKQuantityTypeIdentifierBodyFatPercentage -> Body Fat Percentage."""
    short = re.sub(r"^HK\w*?TypeIdentifier", "", text(value, 80)) or "Workout"
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", short)


def _zone(line: dict, context: str, fallback: str) -> str:
    """Where the phone was: the zone Health saved with the sample, else the one the app noted, else the batch's."""
    meta, ctx = line.get("metadata"), line.get(context)
    for name in (meta.get("HKTimeZone") if isinstance(meta, dict) else None,
                 ctx.get("timeZoneID") if isinstance(ctx, dict) else None):
        if zone(name) if isinstance(name, str) else None:
            return name
    return fallback


def _kind_of(line: dict) -> str:
    if len(line) == 1:
        key = next(iter(line))
        if key in WRAPPERS:
            if not isinstance(line[key], dict):
                raise BadInput(f"the {key} payload isn't an object")
            return key
        if key not in ("uuid", "type", "kind", "start"):
            raise BadInput("unknown line type")
    return "sample"


def read(raw: bytes, user: str, default_tz: str, protocol_header: str | None = None) -> Batch:
    """The upload as a Batch. BadInput if it breaks the protocol; Unsupported for another version of it."""
    rows = (parse_json(ln, f"line {n}") if len(ln) <= MAX_LINE else _too_long(n)
            for n, ln in enumerate(raw.split(b"\n"), 1) if ln.strip())
    head = next(rows, None)
    if not isinstance(head, dict):
        raise BadInput("there is no header line")
    version = head.get("schemaVersion")
    if version is not None and (type(version) is not int or version != 1) or protocol_header not in (None, "", "1"):
        raise Unsupported(UNSUPPORTED["error"])
    _uuid(head.get("batchID"), "header batchID")
    for key in ("deviceID", "type", "reason"):
        if not isinstance(head.get(key), str) or not head[key]:
            raise BadInput(f"header {key} is missing")
    counts = []
    for kind, key in ORDER:
        n = head.get(key) or 0
        if type(n) is not int or n < 0 or (kind == "profile" and n > 1):
            raise BadInput(f"header {key} isn't a valid count")
        counts.append((kind, n))
    if sum(n for _, n in counts) > MAX_LINES:
        raise TooBig(f"the header declares more than {MAX_LINES} lines")

    tz = head.get("timeZoneID")
    out = Batch(user=user, exported_at=_time(head.get("exportedAt"), "header exportedAt"),
                tz=tz if isinstance(tz, str) and zone(tz) else default_tz)
    at = 1
    for kind, n in counts:
        for _ in range(n):
            line, at = next(rows, None), at + 1
            if not isinstance(line, dict):
                raise BadInput("the header declares more lines than the upload has" if line is None
                               else f"line {at} isn't a JSON object")
            if _kind_of(line) != kind:
                raise BadInput(f"line {at} isn't the {kind} line the header's counts call for")
            if kind == "sample":
                _sample(out, line, f"line {at}")
            elif kind == "deleted":
                if not isinstance(line[kind].get("type"), str):
                    raise BadInput(f"line {at} type is missing")
                out.deletes.append(_uuid(line[kind].get("uuid"), f"line {at} uuid"))
            elif kind == "aggregate":
                _bucket(out, line[kind], f"line {at}")
            else:
                out.ignored[{"route": "Workout route (location)", "series": "Workout series",
                             "activitySummary": "Activity rings", "profile": "Profile"}[kind]] += 1
    if next(rows, None) is not None:
        raise BadInput("the upload has more lines than the header declares")
    return out


def _too_long(n: int):
    raise TooBig(f"line {n} is over {MAX_LINE >> 20} MB")


def _sample(out: Batch, line: dict, where: str) -> None:
    uid, type_, kind = _uuid(line.get("uuid"), f"{where} uuid"), line.get("type"), line.get("kind")
    if not isinstance(type_, str) or not type_:
        raise BadInput(f"{where} type is missing")
    if not isinstance(kind, str) or kind not in KINDS:
        raise BadInput(f"{where} has an unknown kind")
    detail = KINDS[kind]
    if detail and not isinstance(line.get(detail), (dict, list)):
        raise BadInput(f"{where} has no {detail} detail")
    start = _time(line.get("start"), f"{where} start")
    end = _time(line["end"], f"{where} end") if line.get("end") else start
    metric, value, stage = TYPES.get(type_), number(line.get("value")), None
    if kind == "category" and type_ == SLEEP:
        code = line.get("category")
        stage = STAGES[code] if type(code) is int and 0 <= code < len(STAGES) else None
        keep = stage and 0 < end - start <= LONGEST_SLEEP_SAMPLE
        metric = "sleep"
    else:
        keep = kind == "workout" or kind == "quantity" and metric and value is not None and value >= 0
    if not (keep and end >= start and in_range(start) and in_range(end)):
        out.ignored[_name(type_)] += 1
        return
    tz = _zone(line, "startContext", out.tz)
    row = {"uid": uid, "start": round(start), "end": round(end), "tz": tz, "day": day_of(start, tz),
           "source": text(line.get("sourceName")),
           "source_id": f"{text(line.get('sourceBundleID'))}|{text(line.get('device')) or text(line.get('sourceName'))}"}
    if kind == "workout":
        w = line["workout"]
        if not isinstance(w, dict) or not isinstance(w.get("activityType"), str) or number(w.get("duration")) is None:
            raise BadInput(f"{where} workout needs activityType and duration")
        heart = w.get("statisticsDetail")
        heart = heart.get(Q + "HeartRate") if isinstance(heart, dict) else None
        out.workouts.append({**row, "activity": text(w["activityType"], 60), "duration_s": number(w["duration"]),
                             "energy_kcal": number(w.get("totalEnergyKcal")),
                             "distance_m": number(w.get("totalDistanceMeters")),
                             "avg_heart_rate": number(heart.get("avg")) if isinstance(heart, dict) else None})
    else:
        out.samples.append({**row, "metric": metric, "value": value if metric != "sleep" else None, "stage": stage})


def _bucket(out: Batch, a: dict, where: str) -> None:
    type_, func, per, unit, device = (a.get(k) for k in ("type", "func", "intervalValue", "intervalUnit", "deviceFilter"))
    if not isinstance(type_, str) or not type_:
        raise BadInput(f"{where} type is missing")
    for name, value, allowed in (("func", func, FUNCS), ("intervalUnit", unit, UNITS), ("deviceFilter", device, DEVICES)):
        if not isinstance(value, str) or value not in allowed:
            raise BadInput(f"{where} has an unknown {name}")
    if type(per) is not int or not 1 <= per <= 100_000:
        raise BadInput(f"{where} intervalValue isn't a valid count")
    start, end = _time(a.get("bucketStart"), f"{where} bucketStart"), _time(a.get("bucketEnd"), f"{where} bucketEnd")
    if end <= start:
        raise BadInput(f"{where} bucketEnd isn't after bucketStart")
    if a.get("value") is not None and number(a["value"]) is None:
        raise BadInput(f"{where} value isn't a number")
    metric = TYPES.get(type_)
    if not metric or func == "duration" or func == "sum" and metric not in SUMS or not (in_range(start) and in_range(end)):
        out.ignored[f"{_name(type_)} ({func} per {unit})"] += 1
        return
    tz = _zone(a, "bucketStartContext", out.tz)
    out.buckets.append({"metric": metric, "func": func, "per": per, "unit": unit, "device": device,
                        "start": round(start), "day": day_of(start, tz), "tz": tz, "value": number(a.get("value"))})
