"""Turns raw sleep samples into nights and naps. Pure functions: samples in, sleeps out, no database.

What makes this harder than adding up samples:

* A Watch, the iPhone and other apps can all describe the same night. Adding them up counts it two or three times.
* A night crosses midnight, and a clock change or a flight can happen inside it. So all arithmetic is on instants
  (UTC milliseconds); the time zone is only used to name the day and show the clock.
* Not every sleep is the night: there are naps, and people who sleep during the day.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from .records import local

MINUTE = 60_000
HOUR = 60 * MINUTE
SAME_BLOCK = HOUR               # samples of one source closer than this belong together
LEFTOVER_MIN = 2 * HOUR         # what a second source adds outside the better one's time, if at least this long
SAME_SLEEP = 2 * HOUR           # awake longer than this ends the sleep
AFTERNOON_GAP = 30 * MINUTE     # after an ordinary night, sleep that starts past noon is a nap after this gap
NIGHT_MIN = 2 * HOUR            # less than this is a nap, whenever it was
IN_BED_MIN = 3 * HOUR
MEASURED = ("core", "deep", "rem")
ASLEEP = ("asleep", *MEASURED)
RANK = {"asleep": 0, "awake": 1, "core": 2, "deep": 2, "rem": 2}        # which one wins where a source overlaps itself


@dataclass
class Segment:
    start: int
    end: int
    stage: str
    tz: str
    source: str = ""


@dataclass
class Sleep:
    segments: list[Segment]
    basis: str                  # "stages", "asleep" (no stages known) or "in_bed" (time in bed only)
    nap: bool = False
    minutes: dict[str, int] = field(default_factory=dict)

    def __post_init__(self):
        for stage in ("awake", *ASLEEP):
            self.minutes[stage] = round(sum(s.end - s.start for s in self.segments if s.stage == stage) / MINUTE)

    @property
    def start(self) -> int:
        return self.segments[0].start

    @property
    def end(self) -> int:
        return self.segments[-1].end

    @property
    def bed(self) -> datetime:
        return local(self.start, self.segments[0].tz)

    @property
    def wake(self) -> datetime:
        return local(self.end, self.segments[-1].tz)

    @property
    def day(self) -> date:
        """The day it belongs to: the one you woke up on."""
        return self.wake.date()

    @property
    def asleep_min(self) -> int | None:
        if self.basis == "in_bed":
            return None
        return round(sum(s.end - s.start for s in self.segments if s.stage in ASLEEP) / MINUTE)

    @property
    def span_min(self) -> int:
        return round((self.end - self.start) / MINUTE)

    @property
    def sources(self) -> list[str]:
        return sorted({s.source for s in self.segments if s.source})


def _flatten(rows: list[Segment]) -> list[Segment]:
    """Overlapping samples as one timeline: each moment once, a measured stage before "awake" before plain "asleep"."""
    edges = sorted({t for r in rows for t in (r.start, r.end)})
    rows, out, active, i = sorted(rows, key=lambda r: r.start), [], [], 0
    for a, b in zip(edges, edges[1:]):
        while i < len(rows) and rows[i].start <= a:
            active.append(rows[i])
            i += 1
        active = [r for r in active if r.end > a]
        if not active:
            continue
        best = max(active, key=lambda r: (RANK[r.stage], r.start))
        if out and out[-1].end == a and (out[-1].stage, out[-1].tz) == (best.stage, best.tz):
            out[-1].end = b
        else:
            out.append(Segment(a, b, best.stage, best.tz, best.source))
    return out


def _split(rows: list[Segment], gap: int) -> list[list[Segment]]:
    parts, end = [], None
    for r in sorted(rows, key=lambda r: r.start):
        if end is None or r.start - end > gap:
            parts.append([])
            end = r.end
        parts[-1].append(r)
        end = max(end, r.end)
    return parts


def _length(rows: list[Segment], stages) -> int:
    return sum(r.end - r.start for r in rows if r.stage in stages)


def _outside(rows: list[Segment], start: int, end: int) -> list[Segment]:
    """The parts of `rows` that are not between start and end."""
    out = []
    for r in rows:
        if r.start < start:
            out.append(Segment(r.start, min(r.end, start), r.stage, r.tz, r.source))
        if r.end > end:
            out.append(Segment(max(r.start, end), r.end, r.stage, r.tz, r.source))
    return out


def one_timeline(samples) -> list[Segment]:
    """One source at a time. Where two cover the same sleep, the one that measured stages the longest is used and the
    other is dropped, unless it goes on for LEFTOVER_MIN beyond it (a Watch whose battery died at 3 AM)."""
    by_source: dict[str, list[Segment]] = {}
    for s in samples:
        if s["stage"] in RANK and s["end"] > s["start"]:
            by_source.setdefault(s["source_id"], []).append(
                Segment(s["start"], s["end"], s["stage"], s["tz"], s["source"]))
    blocks = [_flatten(part) for rows in by_source.values() for part in _split(rows, SAME_BLOCK)]
    blocks.sort(key=lambda b: (_length(b, MEASURED), _length(b, ASLEEP), -b[0].start), reverse=True)
    taken: list[list[Segment]] = []
    for block in blocks:
        rest, overlaps = block, False
        for t in taken:
            if rest and rest[0].start < t[-1].end and rest[-1].end > t[0].start:
                overlaps = True
                rest = _outside(rest, t[0].start, t[-1].end)
        if overlaps:
            rest = [s for part in _split(rest, 0) if part[-1].end - part[0].start >= LEFTOVER_MIN for s in part]
        if rest:
            taken.append(rest)
    return sorted((s for t in taken for s in t), key=lambda s: s.start)


def _is_new_sleep(first: Segment, last: Segment, nxt: Segment) -> bool:
    gap = nxt.start - last.end
    if gap > SAME_SLEEP:
        return True
    begins, bed = local(nxt.start, nxt.tz), local(first.start, first.tz)
    ordinary = bed.replace(tzinfo=None) < datetime.combine(begins.date(), time(6))
    return gap > AFTERNOON_GAP and begins.hour >= 12 and ordinary


def sleeps(samples, now_ms: float) -> list[Sleep]:
    """Every separate sleep, oldest first. "Awake" counts only between falling asleep and the last waking."""
    samples = list(samples)
    timeline = one_timeline(samples)
    groups: list[list[Segment]] = []
    for s in timeline:
        if s.stage == "awake":
            continue
        if not groups or _is_new_sleep(groups[-1][0], groups[-1][-1], s):
            groups.append([])
        groups[-1].append(s)
    out = []
    for g in groups:
        rows = [s for s in timeline if s.start >= g[0].start and s.end <= g[-1].end]
        out.append(Sleep(rows, "stages" if any(s.stage in MEASURED for s in rows) else "asleep"))
    # An iPhone without a Watch may only know the time in bed. Used where nothing better exists, and never one that
    # hasn't ended: tonight's schedule isn't a night.
    beds = [Segment(s["start"], s["end"], "in_bed", s["tz"], s["source"]) for s in samples if s["stage"] == "in_bed"]
    for part in _split(beds, AFTERNOON_GAP):
        start, last = part[0], max(part, key=lambda s: s.end)
        if last.end - start.start >= IN_BED_MIN and last.end <= now_ms \
                and not any(x.start < last.end and x.end > start.start for x in out):
            whole = [Segment(start.start, last.end, "in_bed", start.tz, start.source)]
            if last.tz != start.tz:
                whole = [Segment(start.start, last.start, "in_bed", start.tz, start.source), last]
            out.append(Sleep(whole, "in_bed"))
    return sorted(out, key=lambda s: s.start)


def nights(samples, now_ms: float) -> dict[date, dict]:
    """{day: {"night": Sleep or None, "naps": [Sleep]}}, by the day of waking up. The night is that day's longest
    sleep, whatever the hour, so night shifts work too; anything else that day is a nap."""
    days: dict[date, list[Sleep]] = {}
    for s in sleeps(samples, now_ms):
        days.setdefault(s.day, []).append(s)
    out = {}
    for day, found in days.items():
        real = [s for s in found if s.basis != "in_bed"]
        best = max(real, key=lambda s: s.asleep_min, default=None)
        if best is None or best.asleep_min * MINUTE < NIGHT_MIN:
            best = max((s for s in found if s.basis == "in_bed"), key=lambda s: s.span_min, default=None)
        naps = [s for s in real if s is not best]
        for s in naps:
            s.nap = True
        out[day] = {"night": best, "naps": naps}
    return out


def window(day_first: date, day_last: date) -> tuple[float, float]:
    """The instants to load so that every sleep ending on those days is complete, in any time zone."""
    pad = timedelta(days=2)
    epoch = datetime(1970, 1, 1)
    return ((datetime.combine(day_first, time()) - pad - epoch).total_seconds() * 1000,
            (datetime.combine(day_last, time()) + pad - epoch).total_seconds() * 1000)
