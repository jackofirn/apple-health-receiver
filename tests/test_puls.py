"""The Puls Sync Protocol v1, against the project's own published fixtures and its documented rules."""
import gzip
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from conftest import ms
from health_receiver.puls import SLEEP, UNSUPPORTED, Q

FIXTURES = Path(__file__).parent / "fixtures" / "puls"
# Kinds this receiver drops on purpose, so its counts are lower than the reference server's.
DROPPED = {"02": {"routePoints": 0, "seriesPoints": 0}, "03": {"activitySummaries": 0}, "07": {"accepted": 0},
           "08": {"activitySummaries": 0}}


def sample(type_, start, end=None, **more):
    return {"uuid": str(uuid.uuid4()).upper(), "type": type_, "kind": "quantity", "start": ms(start) + .25,
            "end": ms(end or start) + .25, "sourceName": "Watch", "sourceBundleID": "com.apple.health.x", **more}


def stage(start, end, code, **more):
    return sample(SLEEP, start, end, kind="category", category=code, **more)


def total(start, end, value, unit="day", type_="StepCount", **more):
    return {"aggregate": {"type": Q + type_, "func": "sum", "intervalValue": 1, "intervalUnit": unit, "deviceFilter": "all",
                          "bucketStart": ms(start), "bucketEnd": ms(end), "value": value, **more}}


def test_the_published_fixtures(rx):
    for f in sorted(FIXTURES.glob("*.ndjson")):
        want = json.loads(f.with_name(f.stem + ".expected.json").read_text())
        r = rx.raw(gzip.compress(f.read_bytes()))
        counts = {**want["response"], **DROPPED.get(f.name[:2], {})}
        assert r.status_code == want["status"], f.name
        assert {k: r.json()[k] for k in counts} == counts, f.name
        again = rx.raw(gzip.compress(f.read_bytes()))
        assert again.status_code == 200 and again.json()["accepted"] == 0, f.name
    assert [w["activity"] for w in rx.export("workouts")] == ["running"]


def test_no_location_or_other_private_kinds_reach_the_disk(rx):
    for f in sorted(FIXTURES.glob("*.ndjson")):
        rx.raw(f.read_bytes(), "identity")
    stored = b"".join(p.read_bytes() for p in rx.cfg.db.parent.glob("health.db*"))
    for secret in (b"37.33", b"Ibuprofen", b"sinusRhythm", b"happy", b"631152000000"):
        assert secret not in stored


def test_connection_test(rx):
    assert rx.http.get("/v1/capabilities").status_code == 401
    caps = rx.http.get("/v1/capabilities", headers=rx.auth).json()
    assert caps["protocolVersions"] == [1] and "batches" in caps["features"]


@pytest.mark.parametrize("header", [None, "Bearer wrong", "Bearer ", "Basic x", "Bearer \u00e9"])
def test_the_token_is_required_everywhere(rx, header):
    h = {"Authorization": header.encode("latin-1")} if header else {}
    assert rx.http.post("/v1/batches", content=b"x", headers=h).status_code == 401
    assert rx.http.post("/v1/records", content=b"x", headers=h).status_code == 401
    assert rx.http.get("/export/sleep.csv", headers=h).status_code == 401


HEAD = {"schemaVersion": 1, "batchID": str(uuid.uuid4()), "deviceID": "d", "type": "t", "reason": "manual",
        "exportedAt": 1.7e12, "sampleCount": 0, "deletionCount": 0}
OK = {"uuid": str(uuid.uuid4()), "type": Q + "HeartRate", "kind": "quantity", "start": 1.7e12, "value": 60}


@pytest.mark.parametrize("lines", [
    [], ["text"], [{**HEAD, "batchID": "x"}], [{**HEAD, "sampleCount": 1}], [HEAD, OK], [{**HEAD, "sampleCount": -1}],
    [{**HEAD, "sampleCount": True}, OK], [{**HEAD, "exportedAt": "now"}],
    [{**HEAD, "sampleCount": 1}, {"mystery": {}}], [{**HEAD, "deletionCount": 1}, OK],
    [{**HEAD, "sampleCount": 1}, {**OK, "kind": "mystery"}], [{**HEAD, "sampleCount": 1}, {**OK, "kind": []}],
    [{**HEAD, "sampleCount": 1}, {**OK, "uuid": "1"}], [{**HEAD, "sampleCount": 1}, {**OK, "start": 0}],
    [{**HEAD, "sampleCount": 1}, {**OK, "start": 1e300}], [{**HEAD, "sampleCount": 1}, {**OK, "value": float("nan")}],
    [{**HEAD, "sampleCount": 1}, {**OK, "kind": "workout"}], [{**HEAD, "deletionCount": 1}, {"deleted": None}],
])
def test_malformed_uploads_are_a_400(rx, lines):
    r = rx.raw("\n".join(json.dumps(x) for x in lines).encode(), "identity")
    assert r.status_code == 400 and r.json()["error"]


@pytest.mark.parametrize("change", [
    {"type": "SomethingNew"}, {"start": -5e12}, {"value": 10**400}, {"value": None}, {"end": 1.6e12},
    {"metadata": 7, "startContext": "x", "sourceName": "\ud800\x00"}, {"metadata": {"HKTimeZone": "../../etc/passwd"}}])
def test_odd_but_allowed_values_never_break_it(rx, change):
    r = rx.raw("\n".join(json.dumps(x) for x in ({**HEAD, "sampleCount": 1}, {**OK, **change})).encode(), "identity")
    assert r.status_code == 200
    rx.export("samples")


def test_other_versions_bad_bodies_and_users(rx):
    probe = json.dumps(HEAD).encode()
    assert rx.raw(probe, "identity", **{"X-Puls-Protocol": "2"}).json() == UNSUPPORTED
    assert rx.raw(json.dumps({**HEAD, "schemaVersion": 2}).encode(), "identity").json() == UNSUPPORTED
    for body, encoding in ((b"not gzip", "gzip"), (gzip.compress(probe)[:-6], "gzip"), (gzip.compress(probe) + b"x", "gzip"),
                           (probe, "br"), (b"[" * 100_000, "identity"), (b"\xff\xfe", "identity")):
        assert rx.raw(body, encoding).status_code == 400
    assert rx.raw(probe, "identity", **{"X-User-ID": "nobody"}).status_code == 400


def test_size_limits(rx):
    assert rx.raw(b"x" * (rx.cfg.max_body + 1)).status_code == 413
    assert rx.http.post("/v1/batches", content=iter([b"x" * 600_000] * 3), headers=rx.auth).status_code == 413
    bomb = gzip.compress(b" " * (50 << 20))
    assert len(bomb) < rx.cfg.max_body and rx.raw(bomb).status_code == 413


def test_a_redone_night_replaces_the_first_one_and_stays_deleted(rx):
    first = stage("2026-01-10T01:00", "2026-01-10T09:00", 3)
    rx.puls(first)
    got = rx.puls(stage("2026-01-10T01:00", "2026-01-10T07:00", 3), {"deleted": {"uuid": first["uuid"].lower(), "type": SLEEP}})
    assert got["deleted"] == 1
    assert rx.puls(first)["accepted"] == 0                  # a retry that comes in late
    [night] = rx.export("sleep")
    assert (night["day"], night["asleep_min"], night["end"]) == ("2026-01-10", 360, "2026-01-10T07:00:00-05:00")


def test_daily_total_beats_hours_beats_samples(rx):
    steps = [sample(Q + "StepCount", "2026-01-10T09:05", value=300, device="iPhone"),
             sample(Q + "StepCount", "2026-01-10T09:10", value=320, device="Apple Watch"),
             sample(Q + "StepCount", "2026-01-10T15:10", value=100, device="iPhone")]
    rx.puls(*steps)
    assert rx.export("daily")[0]["steps"] == 420            # the same walk, counted by both, once
    rx.puls(total("2026-01-10T09:00", "2026-01-10T10:00", 330, "hour"), total("2026-01-10T15:00", "2026-01-10T16:00", 110, "hour"))
    assert rx.export("daily")[0]["steps"] == 440
    rx.puls(total("2026-01-10T00:00", "2026-01-11T00:00", 455.0))
    assert rx.export("daily")[0]["steps"] == 455


def test_totals_are_replaced_cleared_and_not_undone_by_a_late_retry(rx):
    day = ("2026-01-10T00:00", "2026-01-11T00:00")
    rx.puls(total(*day, 100), exported="2026-01-10T10:00")
    rx.puls(total(*day, 900), exported="2026-01-10T20:00")
    rx.puls(total(*day, 100), exported="2026-01-10T10:00")
    assert rx.export("daily")[0]["steps"] == 900
    rx.puls(total(*day, None), exported="2026-01-10T21:00")
    assert rx.export("daily") == []


def test_the_zone_saved_with_a_sample_names_its_day(rx):
    rx.puls(sample(Q + "RestingHeartRate", "2026-01-10T22:00", value=55, metadata={"HKTimeZone": "Asia/Tokyo"}))
    assert rx.export("daily")[0]["day"] == "2026-01-11"


def test_people_are_kept_apart(rx):
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    beat = sample(Q + "HeartRate", "2026-01-10T09:00", value=61)
    rx.puls(beat, **{"X-User-ID": a.upper()})
    rx.puls(beat, **{"X-User-ID": b})
    assert rx.puls({"deleted": {"uuid": beat["uuid"], "type": "x"}}, **{"X-User-ID": b})["deleted"] == 1
    assert len(rx.export("samples", user=a)) == 1 and rx.export("samples", user=b) == []


def test_eight_uploads_at_once(rx):
    def upload(i):
        return rx.puls(*[sample(Q + "HeartRate", f"2026-01-10T{i:02d}:{m:02d}", value=60) for m in range(30)])["accepted"]
    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(upload, range(8))) == [30] * 8
    assert len(rx.export("samples")) == 240
