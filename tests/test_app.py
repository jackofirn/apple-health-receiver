import logging
import time
from datetime import datetime, timezone

import pytest

from conftest import TOKEN
from health_receiver import cli, fakephone, store
from health_receiver.records import DEMO_USER


def test_simple_format(rx):
    night = {"type": "sleep", "id": "n1", "start": "2026-01-09T23:00", "end": "2026-01-10T06:00", "stage": "core", "source": "Script"}
    data = {"timezone": "Europe/Berlin", "records": [
        night, {"type": "heart_rate", "start": "2026-01-10T08:00:00Z", "value": 61},
        {"type": "workout", "activity": "rowing", "start": "2026-01-10T10:00", "end": "2026-01-10T10:30", "distance_m": 6000},
        {"type": "daily_total", "metric": "steps", "day": "2026-01-10", "value": 8123}]}
    assert rx.simple(data).json()["accepted"] == 3
    rx.simple(data)                                         # sent twice, stored once
    assert len(rx.export("sleep-samples")) == 1 and len(rx.export("workouts")) == 1 and len(rx.export("samples")) == 1
    assert rx.export("sleep")[0]["start"] == "2026-01-09T23:00:00+01:00"
    assert rx.export("daily")[0]["steps"] == 8123
    rx.simple({**data, "records": [{**night, "end": "2026-01-10T07:00"}]})      # the same id: corrected
    assert rx.export("sleep")[0]["asleep_min"] == 480
    assert rx.simple({"delete": ["n1", "unknown"]}).json()["deleted"] == 1
    assert rx.export("sleep") == []


@pytest.mark.parametrize("data", [
    [], {"records": {}}, {"records": [1]}, {"timezone": "Mars/Base"}, {"timezone": 5}, {"delete": [3]},
    {"records": [{"type": "mood", "start": "2026-01-10T08:00"}]}, {"records": [{"type": "steps", "start": "yesterday", "value": 1}]},
    {"records": [{"type": "steps", "start": "2026-01-10T08:00", "value": "9"}]},
    {"records": [{"type": "steps", "start": "2026-01-10T08:00", "value": -9}]},
    {"records": [{"type": "sleep", "start": "2026-01-10T08:00", "end": "2026-01-10T07:00"}]},
    {"records": [{"type": "sleep", "start": "2026-01-10T08:00", "end": "2026-01-10T09:00", "stage": ["core"]}]},
    {"records": [{"type": "daily_total", "metric": "steps", "day": 20260110, "value": 1}]},
    {"records": [{"type": "steps", "start": "0001-01-01T00:00", "value": 1}]}])
def test_simple_format_says_what_is_wrong(rx, data):
    r = rx.simple(data)
    assert r.status_code == 400 and r.json()["error"]


def fill(rx, days=30):
    for body in fakephone.uploads(datetime.now(timezone.utc), "America/New_York", days):
        assert rx.raw(body, **{"X-User-ID": DEMO_USER}).status_code == 200


def test_the_dashboard_with_the_fake_phone(rx):
    assert "/login" in rx.http.get("/", follow_redirects=False).headers["location"]
    rx.login()
    assert "Nothing has arrived yet" in rx.http.get("/").text
    fill(rx)
    before = {k: len(rx.export(k)) for k in ("samples", "sleep", "workouts")}
    fill(rx)                                                # a resend changes nothing
    assert {k: len(rx.export(k)) for k in before} == before and min(before.values()) > 5
    for days in (14, 30, 90, "x"):
        page = rx.http.get("/", params={"days": days, "user": "unknown"})
        assert page.status_code == 200 and "Made-up data" in page.text and "stage by stage" in page.text
    assert not [s for s in rx.export("sleep") if "Typed in" in s["sources"]]
    assert "default-src 'none'" in page.headers["content-security-policy"] and page.headers["cache-control"] == "no-store"


def test_a_thin_page_still_loads(rx):
    """One reading of one kind, whatever it is, never breaks the page."""
    rx.login()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for kind in ("steps", "distance_m", "heart_rate", "resting_heart_rate", "hrv_ms", "weight_kg", "sleep", "workout"):
        rx.http.post("/delete-all", content="confirm=DELETE")
        extra = {"end": now, "start": "2026-01-01T00:00"} if kind == "workout" else {"value": 0}
        if kind == "sleep":
            extra = {"start": (datetime.fromtimestamp(time.time() - 25000, timezone.utc)).isoformat(), "end": now, "stage": "in_bed"}
        assert rx.simple({"records": [{"type": kind, "start": now, **extra}]}).status_code == 200
        assert rx.http.get("/").status_code == 200, kind


def test_text_from_the_sender_is_escaped(rx):
    rx.login()
    now = datetime.now(timezone.utc).isoformat()
    rx.simple({"records": [{"type": "workout", "activity": "<script>x", "source": "=cmd()", "start": now, "end": now}]})
    assert "<script>x" not in rx.http.get("/").text
    assert "'=cmd()" in rx.http.get("/export/workouts.csv").text


def test_sign_in(rx):
    assert rx.http.post("/login", content="token=wrong").status_code == 401
    assert rx.http.post("/login", content=f"token={TOKEN}", headers={"Origin": "http://evil.example"}).status_code == 401
    cookie = rx.login().headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and TOKEN not in cookie
    assert rx.http.get("/", follow_redirects=False).status_code == 200
    until, _, sig = rx.http.cookies["ahr_session"].partition(".")
    for forged in (f"{int(until) + 1}.{sig}", f"1.{sig}", "x", ".", f"{until}.\u00e9"):
        r = rx.http.get("/", headers={"Cookie": f"ahr_session={forged}".encode("latin-1")}, follow_redirects=False)
        rx.http.cookies.clear()
        r = rx.http.get("/", headers={"Cookie": f"ahr_session={forged}".encode("latin-1")}, follow_redirects=False)
        assert r.status_code == 303


def test_delete_everything(rx):
    fill(rx, 3)
    assert rx.http.post("/delete-all", content="confirm=DELETE").status_code == 403            # not signed in
    rx.login()
    assert rx.http.post("/delete-all", content="confirm=DELETE", headers={"Origin": "http://evil.example"}).status_code == 403
    rx.http.post("/delete-all", content="confirm=delete")
    assert rx.export("samples", user=DEMO_USER)
    assert "Everything was deleted" in rx.http.post("/delete-all", content="confirm=DELETE").text
    with store.opened(rx.cfg.db) as con:
        assert [con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in store.TABLES] == [0] * len(store.TABLES)
    assert b"Demo Watch" not in b"".join(p.read_bytes() for p in rx.cfg.db.parent.glob("health.db*"))


def test_logs_hold_no_health_data(rx, caplog):
    caplog.set_level(logging.DEBUG)
    rx.simple({"records": [{"type": "workout", "activity": "secret-sport", "start": "2026-01-10T08:00"},
                           {"type": "heart_rate", "start": "2026-01-10T08:00", "value": 61.75}]})
    rx.simple({"records": [{"type": "secret-type", "start": "2026-01-10T08:00", "value": 61.75}]})
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name == "health_receiver")
    assert "2 new" in ours and "refused" in ours
    assert not [x for x in ("secret", "61.75", "2026-01-10", TOKEN) if x in ours]


def test_a_busy_database_asks_the_sender_to_retry(rx, monkeypatch):
    import sqlite3

    def locked(*_):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(store, "save", locked)
    r = rx.simple({"records": []})
    assert r.status_code == 503 and r.headers["retry-after"]


def test_commands(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AHR_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)
    for name in ("AHR_TOKEN", "AHR_TIMEZONE", "AHR_UNITS"):
        monkeypatch.delenv(name, raising=False)
    cli.main(["token"])
    first = capsys.readouterr().out.strip()
    cli.main(["token", "--rotate"])
    assert len(first) > 30 and capsys.readouterr().out.strip() != first
    cli.main(["export", "sleep", "--out", str(tmp_path / "sleep.csv")])
    assert (tmp_path / "sleep.csv").read_text().startswith("day,kind,start")
    cli.main(["delete-all", "--yes"])
    for name, value in (("AHR_TOKEN", "short"), ("AHR_TIMEZONE", "Mars/Base"), ("AHR_UNITS", "furlongs")):
        with monkeypatch.context() as m:
            m.setenv(name, value)
            with pytest.raises(SystemExit, match="Setting problem"):
                cli.main(["export", "sleep"])
