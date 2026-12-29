"""The SQLite database: storing uploads without duplicates, reading days back, deleting."""
from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .records import READINGS, SUMS, Batch

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY, tz TEXT NOT NULL, uploads INTEGER NOT NULL DEFAULT 0, last_upload REAL);
CREATE TABLE IF NOT EXISTS samples (
    user TEXT NOT NULL, uid TEXT NOT NULL, metric TEXT NOT NULL, start INTEGER NOT NULL, "end" INTEGER NOT NULL,
    day TEXT NOT NULL, tz TEXT NOT NULL, value REAL, stage TEXT, source TEXT NOT NULL, source_id TEXT NOT NULL,
    PRIMARY KEY (user, uid)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS samples_by_day ON samples (user, metric, day);
CREATE INDEX IF NOT EXISTS samples_by_start ON samples (user, metric, start);
CREATE TABLE IF NOT EXISTS workouts (
    user TEXT NOT NULL, uid TEXT NOT NULL, activity TEXT NOT NULL, start INTEGER NOT NULL, "end" INTEGER NOT NULL,
    day TEXT NOT NULL, tz TEXT NOT NULL, duration_s REAL NOT NULL, energy_kcal REAL, distance_m REAL,
    avg_heart_rate REAL, source TEXT NOT NULL, source_id TEXT NOT NULL,
    PRIMARY KEY (user, uid)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS workouts_by_start ON workouts (user, start);
CREATE TABLE IF NOT EXISTS buckets (                    -- totals and averages the phone worked out itself
    user TEXT NOT NULL, metric TEXT NOT NULL, func TEXT NOT NULL, per INTEGER NOT NULL, unit TEXT NOT NULL,
    device TEXT NOT NULL, start INTEGER NOT NULL, day TEXT NOT NULL, tz TEXT NOT NULL, value REAL,
    exported_at REAL NOT NULL,
    PRIMARY KEY (user, metric, func, per, unit, device, start)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS deleted (                    -- so a late retry can't bring a deleted sample back
    user TEXT NOT NULL, uid TEXT NOT NULL, PRIMARY KEY (user, uid)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ignored (                    -- what was sent but isn't stored: names and counts only
    user TEXT NOT NULL, what TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY (user, what)) WITHOUT ROWID;
"""
TABLES = ("users", "samples", "workouts", "buckets", "deleted", "ignored")
MAX_IGNORED_NAMES = 200


def connect(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path, timeout=20, isolation_level=None, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA secure_delete = ON")            # deleted readings are overwritten, not just unlinked
    return con


@contextmanager
def opened(path: Path) -> Iterator[sqlite3.Connection]:
    con = connect(path)
    try:
        yield con
    finally:
        con.close()


def create(path: Path) -> None:
    with opened(path) as con:
        con.execute("PRAGMA journal_mode = WAL")
        con.executescript(SCHEMA)


def _insert(con, table: str, user: str, row: dict, replace: bool) -> int:
    names = ["user", *row]
    cols = ", ".join(f'"{n}"' for n in names)
    clash = "DO NOTHING"
    if replace:
        clash = "DO UPDATE SET " + ", ".join(f'"{n}" = excluded."{n}"' for n in row if n != "uid")
    return con.execute(f"INSERT INTO {table} ({cols}) VALUES ({', '.join('?' * len(names))}) "
                       f"ON CONFLICT (user, uid) {clash}", (user, *row.values())).rowcount


def save(con: sqlite3.Connection, b: Batch) -> dict:
    """Stores one upload in one transaction. The counts it returns are the ones the Puls protocol names (7.1),
    except that `accepted` counts only what is really stored."""
    con.execute("BEGIN IMMEDIATE")                      # the app sends up to 8 uploads at once: one at a time here
    try:
        con.execute("INSERT INTO users (id, tz, uploads, last_upload) VALUES (?, ?, 1, ?) ON CONFLICT (id) DO UPDATE "
                    "SET tz = excluded.tz, uploads = uploads + 1, last_upload = excluded.last_upload",
                    (b.user, b.tz, time.time()))
        gone, accepted, deleted = [(b.user, uid) for uid in b.deletes], 0, 0

        def delete() -> int:
            return sum(con.execute(f"DELETE FROM {t} WHERE user = ? AND uid = ?", key).rowcount
                       for key in gone for t in ("samples", "workouts"))
        if b.replace:                                   # the sender owns the ids: delete, then write
            deleted = delete()
        for table, rows in (("samples", b.samples), ("workouts", b.workouts)):
            for row in rows:
                if b.replace or not con.execute("SELECT 1 FROM deleted WHERE user = ? AND uid = ?",
                                                (b.user, row["uid"])).fetchone():
                    accepted += _insert(con, table, b.user, row, b.replace)
        if not b.replace:                               # protocol 6.3: deletions come after the inserts, and stick
            deleted = delete()
            con.executemany("INSERT OR IGNORE INTO deleted (user, uid) VALUES (?, ?)", gone)
        for r in b.buckets:                             # an older upload that arrives late doesn't undo a newer one
            con.execute("INSERT INTO buckets (user, metric, func, per, unit, device, start, day, tz, value, exported_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO UPDATE SET value = excluded.value, "
                        "day = excluded.day, tz = excluded.tz, exported_at = excluded.exported_at "
                        "WHERE excluded.exported_at >= buckets.exported_at",
                        (b.user, r["metric"], r["func"], r["per"], r["unit"], r["device"], r["start"], r["day"],
                         r["tz"], r["value"], b.exported_at))
        for what, n in b.ignored.items():
            con.execute("INSERT INTO ignored (user, what, n) SELECT ?, ?, ? WHERE (SELECT COUNT(*) FROM ignored "
                        "WHERE user = ?) < ? OR EXISTS (SELECT 1 FROM ignored WHERE user = ? AND what = ?) "
                        "ON CONFLICT DO UPDATE SET n = n + excluded.n",
                        (b.user, what, n, b.user, MAX_IGNORED_NAMES, b.user, what))
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    keys = {(r["metric"], r["func"], r["per"], r["unit"], r["device"], r["start"]) for r in b.buckets}
    return {"accepted": accepted, "deleted": deleted, "duplicates": len(b.samples) + len(b.workouts) - accepted,
            "routePoints": 0, "seriesPoints": 0, "aggregateSamples": len(keys), "activitySummaries": 0,
            "ignored": sum(b.ignored.values())}


# ---- reading -------------------------------------------------------------------
def users(con) -> list[sqlite3.Row]:
    return con.execute("SELECT * FROM users ORDER BY last_upload DESC").fetchall()


def sleep_samples(con, user: str, since_ms: float, until_ms: float) -> list[sqlite3.Row]:
    day = 24 * 3600_000                                 # no sample is longer than a day, so the index can be used
    return con.execute('SELECT start, "end", stage, tz, source, source_id FROM samples WHERE user = ? '
                       "AND metric = 'sleep' AND start > ? AND start < ? AND \"end\" > ? ORDER BY start, \"end\"",
                       (user, since_ms - day, until_ms, since_ms)).fetchall()


def daily(con, user: str, first: str, last: str) -> dict[str, dict]:
    """{day: {metric: value}} from `first` to `last`, both included.

    Totals: the phone's own total for the day, where iPhone and Watch are already merged; else its hourly totals added
    up (a day's total arrives only after the day is over); else the raw samples. Phone and Watch both count the same
    steps, so from raw samples each hour takes the one source that counted most instead of their sum."""
    span, out = (user, first, last), {}

    def put(day, key, value):
        if value is not None:
            out.setdefault(day, {})[key] = value
    marks = ",".join("?" * len(SUMS))
    for day, metric, value in con.execute(
            f"""SELECT day, metric, SUM(best) FROM (
                    SELECT day, metric, hour, MAX(total) AS best FROM (
                        SELECT day, metric, start / 3600000 AS hour, source_id, SUM(value) AS total FROM samples
                        WHERE user = ? AND day BETWEEN ? AND ? AND metric IN ({marks})
                        GROUP BY day, metric, hour, source_id)
                    GROUP BY day, metric, hour) GROUP BY day, metric""", (*span, *SUMS)):
        put(day, metric, value)
    for unit in ("hour", "day"):                        # the better answer is written last
        for device in ("iphone", "watch", "all"):
            for day, metric, value in con.execute(
                    f"SELECT day, metric, SUM(value) FROM buckets WHERE user = ? AND day BETWEEN ? AND ? AND unit = ? "
                    f"AND per = 1 AND func = 'sum' AND device = ? AND metric IN ({marks}) GROUP BY day, metric",
                    (*span, unit, device, *SUMS)):
                put(day, metric, value)
    marks = ",".join("?" * len(READINGS))
    for metric, funcs in (("heart_rate", {"average": "heart_rate_avg", "min": "heart_rate_min", "max": "heart_rate_max"}),
                          *((m, {"average": m, "mostRecent": m}) for m in READINGS[1:])):
        for func, key in funcs.items():
            for day, value in con.execute(
                    "SELECT day, value FROM buckets WHERE user = ? AND day BETWEEN ? AND ? AND unit = 'day' AND per = 1 "
                    "AND metric = ? AND func = ? ORDER BY device = 'all'", (*span, metric, func)):
                put(day, key, value)
    for day, metric, low, high, avg in con.execute(
            f"SELECT day, metric, MIN(value), MAX(value), AVG(value) FROM samples WHERE user = ? AND day BETWEEN ? AND ? "
            f"AND metric IN ({marks}) GROUP BY day, metric", (*span, *READINGS)):
        if metric == "heart_rate":
            put(day, "heart_rate_min", low)
            put(day, "heart_rate_max", high)
            put(day, "heart_rate_avg", avg)
        else:
            put(day, metric, avg)
    return out


def workouts(con, user: str, since_ms: float = 0, limit: int = -1) -> list[sqlite3.Row]:
    return con.execute("SELECT * FROM workouts WHERE user = ? AND start >= ? ORDER BY start DESC LIMIT ?",
                       (user, since_ms, limit)).fetchall()


def extent(con, user: str) -> tuple[str, str] | None:
    """The first and last day that have anything."""
    row = con.execute("SELECT MIN(a), MAX(b) FROM (" + " UNION ALL ".join(
        f"SELECT MIN(day) AS a, MAX(day) AS b FROM {t} WHERE user = :u" for t in ("samples", "workouts", "buckets"))
        + ")", {"u": user}).fetchone()
    return (row[0], row[1]) if row[0] else None


# ---- deleting ------------------------------------------------------------------
def delete_all(con, user: str | None = None) -> int:
    """Erases one person's data, or everyone's, and rewrites the file so nothing is left in its free space."""
    con.execute("BEGIN IMMEDIATE")
    try:
        n = sum(con.execute(f"DELETE FROM {t}" + (f" WHERE {'id' if t == 'users' else 'user'} = ?" if user else ""),
                            (user,) if user else ()).rowcount for t in TABLES)
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("VACUUM")
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return n
