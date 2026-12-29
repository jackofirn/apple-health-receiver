"""A pretend iPhone and Watch: made-up data in the real upload format, for the demo, the tests and trying a setup.

The numbers come from a random generator seeded with the date, so running it twice sends the same samples with the
same ids and nothing is stored twice."""
from __future__ import annotations

import gzip
import json
import random
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime, time, timedelta

from .config import zone
from .puls import ORDER, Q, SLEEP
from .records import DEMO_USER

WATCH = {"sourceName": "Demo Watch", "sourceBundleID": "com.apple.health.demo-watch", "device": "Apple Watch"}
PHONE = {"sourceName": "Demo iPhone", "sourceBundleID": "com.apple.health.demo-phone", "device": "iPhone"}
CORE, DEEP, REM, AWAKE, IN_BED, ASLEEP = 3, 4, 5, 2, 0, 1


def encode(lines: list[dict], exported: datetime, tz: str, seed: str = "") -> bytes:
    """One upload: the header, then the lines in the protocol's order, gzipped."""
    kind = [next(iter(ln)) if len(ln) == 1 else "sample" for ln in lines]
    order = [k for k, _ in ORDER]
    rows = [ln for _, ln in sorted(zip(kind, lines), key=lambda x: order.index(x[0]))]
    head = {"schemaVersion": 1, "clientVersion": "fake-phone", "timeZoneID": tz,
            "batchID": str(uuid.UUID(int=random.Random(f"{seed}{len(lines)}{exported}").getrandbits(128))).upper(),
            "deviceID": "fake-phone", "type": "fake", "reason": "incremental",
            "exportedAt": exported.timestamp() * 1000, **{key: kind.count(k) for k, key in ORDER}}
    return gzip.compress("".join(json.dumps(x) + "\n" for x in (head, *rows)).encode())


class _Day:
    def __init__(self, day: date, tz: str):
        self.day, self.tz, self.r, self.lines = day, tz, random.Random(f"fake {day}"), []

    def at(self, hour: float, day: date | None = None) -> datetime:
        return datetime.combine(day or self.day, time(), zone(self.tz)) + timedelta(hours=hour)

    def sample(self, type_, start: datetime, end: datetime, source, **more) -> dict:
        ms = [x.timestamp() * 1000 for x in (start, end)]
        line = {"uuid": str(uuid.UUID(int=self.r.getrandbits(128), version=4)).upper(), "type": type_, "kind": "quantity",
                "start": ms[0], "end": ms[1], **source, "metadata": {"HKTimeZone": self.tz}, **more}
        self.lines.append(line)
        return line

    def stage(self, start, end, code, source=WATCH):
        return self.sample(SLEEP, start, end, source, kind="category", category=code)

    def night(self) -> None:
        r, bed = self.r, self.at(self.r.gauss(23.4, 0.5) - 24)
        t, end = bed, self.at(r.gauss(7.1, 0.4))
        self.stage(bed - timedelta(minutes=12), end + timedelta(minutes=9), IN_BED, PHONE)
        if self.day.toordinal() % 9 == 4:           # the Watch was on its charger: only the time in bed is known
            return
        self.stage(bed - timedelta(minutes=5), end + timedelta(minutes=4), ASLEEP, PHONE)       # the same night again
        cycle = 0
        while t < end:
            deep, rem = max(6, 38 - 11 * cycle), 9 + 8 * cycle
            for code, mins in ((CORE, 26), (DEEP, deep), (CORE, 18), (REM, rem), (AWAKE, 2 + 3 * (r.random() < .4))):
                stop = min(t + timedelta(minutes=max(1, r.gauss(mins, mins / 6))), end)
                if stop > t:
                    self.stage(t, stop, code)
                t = stop
            cycle += 1

    def activity(self, now: datetime) -> None:
        r, busy = self.r, self.r.uniform(0.6, 1.4)
        for hour in range(7, 23):
            a, b = self.at(hour), self.at(hour + 1)
            steps = round(max(0, r.gauss(560, 330)) * busy)
            for name, value in (("StepCount", steps), ("DistanceWalkingRunning", steps * .74),
                                ("ActiveEnergyBurned", steps * .043), ("FlightsClimbed", steps // 900)):
                self.lines.append({"aggregate": {
                    "type": Q + name, "func": "sum", "intervalValue": 1, "intervalUnit": "hour", "deviceFilter": "all",
                    "bucketStart": a.timestamp() * 1000, "bucketEnd": b.timestamp() * 1000,
                    "value": value if a < now else None}})
            for i in range(4):
                t = a + timedelta(minutes=15 * i + r.random() * 9)
                self.sample(Q + "HeartRate", t, t, WATCH, value=round(r.gauss(78, 9)), unit="count/min")
        for i in range(12):
            t = self.at(.5 + i / 2)
            self.sample(Q + "HeartRate", t, t, WATCH, value=round(r.gauss(56, 3)), unit="count/min")
        t = self.at(9)
        self.sample(Q + "RestingHeartRate", t, t, WATCH, value=round(r.gauss(58, 1.6)), unit="count/min")
        self.sample(Q + "HeartRateVariabilitySDNN", t, t, WATCH, value=round(r.gauss(52, 7), 1), unit="ms")

    def workout(self) -> None:
        kind, pace, burn = self.r.choice([("running", 2.9, 11), ("cycling", 6.4, 8), ("strength_training", 0, 6),
                                          ("walking", 1.4, 5)])
        start, mins = self.at(self.r.uniform(16.5, 18.5)), self.r.uniform(25, 55)
        bpm = self.r.gauss(138 if kind != "walking" else 104, 6)
        self.sample("HKWorkoutTypeIdentifier", start, start + timedelta(minutes=mins), WATCH, kind="workout", workout={
            "activityType": kind, "duration": mins * 60, "totalEnergyKcal": mins * burn,
            "totalDistanceMeters": mins * 60 * pace or None,
            "statisticsDetail": {Q + "HeartRate": {"min": bpm - 30, "avg": bpm, "max": bpm + 22}}})
        for i in range(int(mins // 5)):
            t = start + timedelta(minutes=5 * i)
            self.sample(Q + "HeartRate", t, t, WATCH, value=round(self.r.gauss(bpm, 8)), unit="count/min")


def uploads(now: datetime, tz: str, days: int = 30) -> list[bytes]:
    """The last `days` days, one upload a day, nothing later than `now`."""
    out, today = [], now.astimezone(zone(tz)).date()
    for back in range(days - 1, -1, -1):
        d = _Day(today - timedelta(days=back), tz)
        d.night()
        d.activity(now)
        if d.day.toordinal() % 5 == 1:
            nap = d.at(d.r.uniform(13.5, 16))
            d.stage(nap, nap + timedelta(minutes=d.r.uniform(22, 60)), CORE)
        if d.day.toordinal() % 3 != 0:
            d.workout()
        lines = [ln for ln in d.lines if len(ln) == 1 or ln["end"] <= now.timestamp() * 1000]
        out.append(encode(lines, now, tz, str(d.day)))
        if back == 2:                               # a mistyped entry, then its deletion: must not show anywhere
            wrong = d.stage(d.at(9), d.at(15), ASLEEP, {"sourceName": "Typed in", "sourceBundleID": "com.apple.Health"})
            out.append(encode([wrong], now, tz))
            out.append(encode([{"deleted": {"uuid": wrong["uuid"], "type": SLEEP}}], now, tz))
    return out


def send(url: str, token: str, bodies: list[bytes], user: str = DEMO_USER) -> dict:
    """Posts the uploads to a running receiver and adds up its answers."""
    total: dict[str, int] = {}
    for body in bodies:
        req = urllib.request.Request(url.rstrip("/") + "/v1/batches", body, {
            "Authorization": f"Bearer {token}", "Content-Type": "application/x-ndjson", "Content-Encoding": "gzip",
            "X-Puls-Protocol": "1", "X-User-ID": user})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                got = json.load(resp)
        except urllib.error.HTTPError as e:
            hint = " (wrong token?)" if e.code == 401 else ""
            raise SystemExit(f"The receiver answered {e.code}{hint}: {e.read(200).decode('utf-8', 'replace')}") from None
        except (OSError, ValueError) as e:
            raise SystemExit(f"Couldn't reach a receiver at {url}: {e}") from None
        for k, v in got.items():
            total[k] = total.get(k, 0) + v
    return total
