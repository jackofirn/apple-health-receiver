"""The hard part: which samples make up a night."""
from datetime import date

from conftest import TZ, ms
from health_receiver import sleep

NOW = ms("2027-01-01T00:00")


def s(start, end, stage, source="watch", tz=TZ):
    return {"start": ms(start, tz), "end": ms(end, tz), "stage": stage, "tz": tz, "source": source, "source_id": source}


def one(*samples, day="2026-01-10"):
    return sleep.nights(samples, NOW)[date.fromisoformat(day)]


def clock(x):
    return f"{x.bed:%H:%M}", f"{x.wake:%H:%M}"


def test_a_night_across_midnight_belongs_to_the_day_of_waking():
    got = sleep.nights([s("2026-01-09T23:10", "2026-01-10T02:00", "core"), s("2026-01-10T02:00", "2026-01-10T02:20", "awake"),
                        s("2026-01-10T02:20", "2026-01-10T06:30", "rem")], NOW)
    assert list(got) == [date(2026, 1, 10)]
    n = got[date(2026, 1, 10)]["night"]
    assert clock(n) == ("23:10", "06:30") and n.asleep_min == 420 and n.minutes["awake"] == 20 and n.basis == "stages"


def test_watch_and_phone_reporting_the_same_night_count_once():
    d = one(s("2026-01-09T22:50", "2026-01-10T07:10", "in_bed", "phone"),
            s("2026-01-09T23:00", "2026-01-10T07:00", "asleep", "phone"),
            s("2026-01-09T23:10", "2026-01-10T03:00", "core"), s("2026-01-10T03:00", "2026-01-10T03:15", "awake"),
            s("2026-01-10T03:15", "2026-01-10T06:45", "deep"))
    assert clock(d["night"]) == ("23:10", "06:45") and d["night"].asleep_min == 440 and d["naps"] == []


def test_the_phone_fills_in_when_the_watch_stopped_early():
    d = one(s("2026-01-09T23:00", "2026-01-10T02:00", "core"), s("2026-01-09T22:45", "2026-01-10T06:30", "asleep", "phone"))
    assert clock(d["night"]) == ("23:00", "06:30") and d["night"].minutes["asleep"] == 270


def test_a_source_that_overlaps_itself_counts_each_minute_once():
    d = one(s("2026-01-09T23:00", "2026-01-10T06:00", "asleep"), s("2026-01-10T01:00", "2026-01-10T02:00", "deep"),
            s("2026-01-10T03:00", "2026-01-10T03:30", "awake"))
    assert d["night"].minutes == {"awake": 30, "asleep": 330, "core": 0, "deep": 60, "rem": 0}


def test_naps_are_kept_apart_from_the_night():
    d = one(s("2026-01-10T00:00", "2026-01-10T07:00", "core"), s("2026-01-10T14:00", "2026-01-10T14:40", "core"))
    assert d["night"].asleep_min == 420 and [n.asleep_min for n in d["naps"]] == [40]
    late = one(s("2026-01-10T04:00", "2026-01-10T11:40", "core"), s("2026-01-10T12:20", "2026-01-10T13:00", "core"))
    assert clock(late["night"]) == ("04:00", "11:40") and len(late["naps"]) == 1
    evening = sleep.nights([s("2026-01-09T19:40", "2026-01-09T20:45", "core"), s("2026-01-10T00:10", "2026-01-10T07:00", "core")], NOW)
    assert evening[date(2026, 1, 9)]["night"] is None and len(evening[date(2026, 1, 9)]["naps"]) == 1
    assert clock(evening[date(2026, 1, 10)]["night"]) == ("00:10", "07:00")


def test_sleeping_during_the_day_is_still_the_night():
    d = one(s("2026-01-09T23:28", "2026-01-10T00:37", "core"), s("2026-01-10T08:30", "2026-01-10T12:30", "core"),
            s("2026-01-10T13:15", "2026-01-10T16:00", "core"))
    assert clock(d["night"]) == ("08:30", "16:00") and len(d["naps"]) == 1


def test_an_hour_awake_at_night_is_one_night():
    d = one(s("2026-01-09T23:00", "2026-01-10T02:00", "core"), s("2026-01-10T03:30", "2026-01-10T07:00", "core"))
    assert clock(d["night"]) == ("23:00", "07:00") and d["night"].asleep_min == 390


def test_clock_changes_count_the_hours_really_slept():
    assert one(s("2026-03-07T23:00", "2026-03-08T07:00", "core"), day="2026-03-08")["night"].asleep_min == 420    # spring
    assert one(s("2026-10-31T23:00", "2026-11-01T07:00", "core"), day="2026-11-01")["night"].asleep_min == 540    # autumn


def test_a_flight_shows_each_end_on_its_own_clock():
    d = one(s("2026-01-09T22:00", "2026-01-10T01:00", "core"), s("2026-01-10T07:00", "2026-01-10T10:00", "core", tz="Europe/Paris"))
    assert clock(d["night"]) == ("22:00", "10:00") and d["night"].asleep_min == 360 and d["night"].span_min == 360


def test_time_in_bed_only_when_nothing_better_and_only_once_it_ended():
    bed = s("2026-01-09T23:00", "2026-01-10T07:00", "in_bed", "phone")
    n = one(bed)["night"]
    assert n.basis == "in_bed" and n.asleep_min is None and n.span_min == 480
    assert sleep.nights([bed], ms("2026-01-10T01:00")) == {}
