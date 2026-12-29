"""Works out what the page shows: numbers, and the geometry of its charts. The template only draws it."""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta

from . import sleep, store
from .config import Config
from .records import DEMO_USER, local

W, LEFT, RIGHT = 760, 80, 24                    # chart width and margins, in SVG units
RANGES = (14, 30, 90)
LANES = ("awake", "rem", "core", "deep", "asleep")
STAGE_NAMES = {"awake": "Awake", "rem": "REM", "core": "Core", "deep": "Deep", "asleep": "Asleep"}


def hm(minutes: float | None) -> str:
    return "" if minutes is None else f"{int(minutes) // 60}h {int(minutes) % 60:02d}m"


def _short(d: date) -> str:
    return f"{d:%a} {d.day} {d:%b}"


def _x(share: float) -> float:
    return round(LEFT + share * (W - LEFT - RIGHT), 1)


def hypnogram(s: sleep.Sleep) -> dict:
    """The night stage by stage, one lane per stage."""
    lanes = [k for k in LANES if s.minutes[k]]
    span = s.end - s.start
    bars = []
    for seg in s.segments:
        a, b = local(seg.start, seg.tz), local(seg.end, seg.tz)
        x = _x((seg.start - s.start) / span)
        bars.append({"x": x, "w": max(round(_x((seg.end - s.start) / span) - x, 1), 1), "y": lanes.index(seg.stage) * 30 + 6,
                     "stage": seg.stage, "tip": f"{STAGE_NAMES[seg.stage]}, {a:%H:%M} to {b:%H:%M}"})
    first = s.bed.replace(minute=0, second=0, microsecond=0)
    ticks = [{"x": _x((t.timestamp() * 1000 - s.start) / span), "label": f"{local(t.timestamp() * 1000, str(first.tzinfo)):%H:%M}"}
             for t in (datetime.fromtimestamp(first.timestamp() + 3600 * i, first.tzinfo) for i in range(1, 25))
             if s.start <= t.timestamp() * 1000 <= s.end]
    step = 1 + len(ticks) // 10
    return {"lanes": [{"name": STAGE_NAMES[k], "y": i * 30 + 20, "minutes": s.minutes[k]} for i, k in enumerate(lanes)],
            "bars": bars, "ticks": ticks[::step], "h": len(lanes) * 30 + 6}


def _place(s: sleep.Sleep, day: date) -> tuple[float, float]:
    """(start, end) in hours from midnight at the start of `day`. The end is the clock time of waking and the bar's
    length is the real time slept, so a clock change or a flight doesn't stretch it."""
    wake = s.wake
    end = (datetime.combine(wake.date(), wake.time().replace(tzinfo=None)) - datetime.combine(day, datetime.min.time())
           ).total_seconds() / 3600
    return end - (s.end - s.start) / 3600_000, end


def nights_chart(days: list[date], found: dict) -> dict | None:
    marks = []
    for i, day in enumerate(days):
        d = found.get(day) or {"night": None, "naps": []}
        for s in ([d["night"]] if d["night"] else []) + d["naps"]:
            a, b = _place(s, day)
            kind = "nap" if s.nap else "bed" if s.basis == "in_bed" else "night"
            marks.append({"a": a, "b": b, "row": i, "kind": kind,
                          "tip": f"{_short(day)}, {'nap' if s.nap else 'night'}: {s.bed:%H:%M} to {s.wake:%H:%M}, "
                                 + (f"{hm(s.asleep_min)} asleep" if s.asleep_min is not None else f"{hm(s.span_min)} in bed")})
    if not marks:
        return None
    lo, hi = int(min(m["a"] for m in marks) // 1), int(-(-max(m["b"] for m in marks) // 1))
    lo, hi = lo - lo % 2, hi + hi % 2
    for m in marks:
        m["x"] = _x((m["a"] - lo) / (hi - lo))
        m["w"] = max(round(_x((m["b"] - lo) / (hi - lo)) - m["x"], 1), 3)
        m["y"] = m["row"] * 20 + 4
    step = 2 if hi - lo <= 24 else 4
    return {"marks": marks, "h": len(days) * 20 + 4,
            "rows": [{"label": f"{d:%a} {d.day}", "y": i * 20 + 14} for i, d in enumerate(days)],
            "ticks": [{"x": _x((h - lo) / (hi - lo)), "label": f"{h % 24:02d}:00"} for h in range(lo, hi + 1, step)],
            "beds": any(m["kind"] == "bed" for m in marks), "naps": any(m["kind"] == "nap" for m in marks)}


def _scale(low: float, high: float) -> list[float]:
    """Round axis values that cover low to high."""
    raw = max(high - low, 1) / 4
    power = 10 ** (len(str(int(raw))) - 1)
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)
    step = max(step, 1)
    first = int(low // step)
    return [first * step + i * step for i in range(int(-(-(high - first * step) // step)) + 1)]


def _columns(days: list[date]) -> tuple[list[float], float]:
    slot = (W - LEFT - RIGHT) / len(days)
    return [round(LEFT + slot * (i + .5), 1) for i in range(len(days))], round(min(slot - 2, 22), 1)


def _day_ticks(days, xs):
    step = -(-len(days) // 7)
    return [{"x": x, "label": f"{d.day} {d:%b}"} for i, (d, x) in enumerate(zip(days, xs)) if (len(days) - 1 - i) % step == 0]


def steps_chart(days: list[date], daily: dict) -> dict | None:
    values = [daily.get(d.isoformat(), {}).get("steps") for d in days]
    if not any(values):
        return None
    axis, (xs, w), h = _scale(0, max(v or 0 for v in values)), _columns(days), 170
    bars = [{"x": round(x - w / 2, 1), "w": w, "h": round(v / axis[-1] * h, 1), "y": round(h + 10 - v / axis[-1] * h, 1),
             "tip": f"{_short(d)}: {v:,.0f} steps"} for d, x, v in zip(days, xs, values) if v]
    return {"bars": bars, "base": h + 10, "ticks": _day_ticks(days, xs),
            "axis": [{"y": round(h + 10 - v / axis[-1] * h, 1), "label": f"{v:,.0f}"} for v in axis]}


def heart_chart(days: list[date], daily: dict) -> dict | None:
    got = [(d, daily.get(d.isoformat(), {})) for d in days]
    seen = [v for _, x in got for k in ("heart_rate_min", "heart_rate_max", "resting_heart_rate") if (v := x.get(k))]
    if not seen:
        return None
    axis, (xs, w), h = _scale(min(seen), max(seen)), _columns(days), 170
    w = min(w, 10)

    def y(v):
        return round(10 + h * (1 - (v - axis[0]) / (axis[-1] - axis[0])), 1)
    bars, dots = [], []
    for (d, x), at in zip(got, xs):
        tip = []
        if "heart_rate_min" in x and "heart_rate_max" in x:
            tip.append(f"{x['heart_rate_min']:.0f} to {x['heart_rate_max']:.0f} bpm")
        if "resting_heart_rate" in x:
            tip.append(f"resting {x['resting_heart_rate']:.0f}")
        tip = f"{_short(d)}: {', '.join(tip)}"
        if "heart_rate_min" in x and "heart_rate_max" in x:
            top, low = y(x["heart_rate_max"]), y(x["heart_rate_min"])
            bars.append({"x": round(at - w / 2, 1), "w": w, "y": top, "h": max(round(low - top, 1), 2), "tip": tip})
        if "resting_heart_rate" in x:
            dots.append({"x": at, "y": y(x["resting_heart_rate"]), "tip": tip})
    return {"bars": bars, "dots": dots, "r": 4 if len(days) <= 30 else 3, "base": h + 10, "ticks": _day_ticks(days, xs),
            "axis": [{"y": y(v), "label": f"{v:g}"} for v in axis]}


def _ago(seconds: float) -> str:
    minutes = max(0, int(seconds // 60))
    if minutes < 2:
        return "just now"
    if minutes < 120:
        return f"{minutes} minutes ago"
    return f"{minutes // 60} hours ago" if minutes < 48 * 60 else f"{minutes // 1440} days ago"


def build(con, cfg: Config, wanted: str | None, days: int) -> dict:
    """Everything the template needs. `wanted` is a person's id; unknown or missing means the one who uploaded last."""
    people = store.users(con)
    out = {"cfg": cfg, "people": [{"id": p["id"], "label": "Demo (made-up)" if p["id"] == DEMO_USER else f"Person {p['id'][:8]}"}
                                  for p in people], "range": days, "ranges": RANGES, "person": None}
    person = next((p for p in people if p["id"] == wanted), people[0] if people else None)
    if person is None:
        return out
    now = time.time()
    today = local(now * 1000, person["tz"]).date()
    span = [today - timedelta(days=i) for i in range(days - 1, -1, -1)]
    daily = store.daily(con, person["id"], span[0].isoformat(), today.isoformat())
    found = sleep.nights(store.sleep_samples(con, person["id"], *sleep.window(span[0], today)), now * 1000)
    measured = [d["night"] for day, d in found.items() if d["night"] and d["night"].asleep_min and day >= span[0]]
    latest_day = max((d for d in found if span[0] <= d <= today and found[d]["night"]), default=None)
    last = found[latest_day]["night"] if latest_day else None
    latest = {}
    for d in span:
        for k, v in daily.get(d.isoformat(), {}).items():
            latest[k] = (v, "today" if d == today else _short(d))
    mile = cfg.units == "imperial"

    def distance(m):
        return "" if not m else f"{m / (1609.344 if mile else 1000):.1f} {'mi' if mile else 'km'}"
    first_ms = datetime.combine(span[0], datetime.min.time()).timestamp() * 1000 - 86_400_000
    shown = [w for w in store.workouts(con, person["id"], first_ms) if w["day"] >= span[0].isoformat()]
    table = [{"day": _short(d), "steps": x.get("steps"), "distance": distance(x.get("distance_m")),
              "energy": x.get("active_energy_kcal"), "low": x.get("heart_rate_min"), "high": x.get("heart_rate_max"),
              "resting": x.get("resting_heart_rate"), "hrv": x.get("hrv_ms"),
              "night": (found.get(d) or {}).get("night"), "naps": (found.get(d) or {}).get("naps", [])}
             for d in reversed(span) for x in [daily.get(d.isoformat(), {})]]
    weight = latest.get("weight_kg")
    out.update(
        person=person["id"], is_demo=person["id"] == DEMO_USER, tz=person["tz"], ago=_ago(now - person["last_upload"]),
        uploads=person["uploads"], last=last, last_day="Last night" if latest_day == today else latest_day and _short(latest_day),
        hyp=hypnogram(last) if last and last.basis != "in_bed" else None, hm=hm,
        average=round(sum(s.asleep_min for s in measured) / len(measured)) if measured else None, measured=len(measured),
        nights=nights_chart(list(reversed(span)), found), steps=steps_chart(span, daily), heart=heart_chart(span, daily),
        latest=latest, weight=weight and (f"{weight[0] * 2.20462262:.1f} lb" if mile else f"{weight[0]:.1f} kg", weight[1]),
        workouts=[{"when": f"{_short(local(w['start'], w['tz']).date())}, {local(w['start'], w['tz']):%H:%M}",
                   "activity": w["activity"].replace("_", " ").capitalize(), "minutes": round(w["duration_s"] / 60),
                   "distance": distance(w["distance_m"]), "energy": w["energy_kcal"], "heart": w["avg_heart_rate"],
                   "source": w["source"]} for w in shown],
        table=table, ignored=con.execute("SELECT what, n FROM ignored WHERE user = ? ORDER BY n DESC", (person["id"],)).fetchall())
    return out
