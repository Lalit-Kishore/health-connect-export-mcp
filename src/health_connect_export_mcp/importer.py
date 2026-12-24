"""Copies a Health Connect export (the .zip Android writes) into the local history.

Safe to run again: nothing is added twice, and older history stays when an export no longer has it.
GPS routes are in the export too. They are never read, and never copied.
"""

import hashlib
import os
import sqlite3
import tempfile
import threading
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

from . import history

EXPORT_NAME = "health_connect_export.db"
MAX_BYTES = 4_000_000_000

SCHEMA = """
create table if not exists sleep(app text, start_ms int, end_ms int, day text, bed text, wake text, nap int,
    asleep_ms int, deep_ms int, rem_ms int, light_ms int, awake_ms int, stages text, primary key(app, start_ms));
create table if not exists workouts(app text, start_ms int, end_ms int, day text, start text, type int, kcal real, km real,
    primary key(app, start_ms));
create table if not exists heart_rate(app text, ms int, day text, local text, bpm int, primary key(app, ms));
create table if not exists hrv(app text, ms int, value real, primary key(app, ms));
create table if not exists blood_oxygen(app text, ms int, value real, primary key(app, ms));
create table if not exists breathing(app text, ms int, value real, primary key(app, ms));
create table if not exists steps(app text, ms int, day text, count int, primary key(app, ms));
create table if not exists energy(app text, ms int, day text, kcal real, primary key(app, ms));
create table if not exists resting_hr(day text primary key, bpm int);
create table if not exists meta(key text primary key, value text);
create index if not exists heart_rate_day on heart_rate(day);
create index if not exists heart_rate_ms on heart_rate(ms);
create index if not exists hrv_ms on hrv(ms);
create index if not exists blood_oxygen_ms on blood_oxygen(ms);
create index if not exists breathing_ms on breathing(ms);
create index if not exists steps_day on steps(day);
create index if not exists energy_day on energy(day);
create index if not exists workouts_day on workouts(day);
create index if not exists sleep_day on sleep(day);
"""

# Times in the export are UTC milliseconds with a separate offset in seconds, so add it to get local time.
DAY = "date({0}/1000 + {1}, 'unixepoch')"
CLOCK = "strftime('%H:%M', {0}/1000 + {1}, 'unixepoch')"
APP = "coalesce((select package_name from application_info_table i where i.row_id = r.app_info_id), 'unknown')"


def _stage_sum(*stages: int) -> str:
    return (f"coalesce((select sum(stage_end_time - stage_start_time) from sleep_stages_table "
            f"where parent_key = r.row_id and stage_type in ({','.join(map(str, stages))})), 0)")


def _during_workout(table: str, column: str) -> str:
    return (f"(select sum({column}) / 1000 from {table} x where x.app_info_id = r.app_info_id "
            f"and x.start_time >= r.start_time and x.end_time <= r.end_time)")


# history table -> query on the export. Sleep belongs to the day you woke up. Stages: 1, 3, 7 awake,
# 2 asleep (kind unknown), 4 light, 5 deep, 6 REM. Energy is in calories and distance in metres.
QUERIES = {
    "sleep": f"""select {APP}, start_time, end_time, {DAY.format('end_time', 'end_zone_offset')},
        {CLOCK.format('start_time', 'start_zone_offset')}, {CLOCK.format('end_time', 'end_zone_offset')},
        upper(coalesce(title, '')) = 'NAP',
        case when exists(select 1 from sleep_stages_table where parent_key = r.row_id)
             then {_stage_sum(2, 4, 5, 6)} else end_time - start_time end,
        {_stage_sum(5)}, {_stage_sum(6)}, {_stage_sum(4)}, {_stage_sum(1, 3, 7)}, row_id
        from sleep_session_record_table r""",
    "workouts": f"""select {APP}, start_time, end_time, {DAY.format('start_time', 'start_zone_offset')},
        {CLOCK.format('start_time', 'start_zone_offset')}, exercise_type,
        coalesce({_during_workout('active_calories_burned_record_table', 'energy')},
                 {_during_workout('total_calories_burned_record_table', 'energy')}),
        {_during_workout('distance_record_table', 'distance')}
        from exercise_session_record_table r""",
    "heart_rate": f"""select {APP}, epoch_millis, {DAY.format('epoch_millis', 'start_zone_offset')},
        datetime(epoch_millis/1000 + start_zone_offset, 'unixepoch'), beats_per_minute
        from heart_rate_record_series_table s join heart_rate_record_table r on r.row_id = s.parent_key""",
    "hrv": f"select {APP}, time, heart_rate_variability_millis from heart_rate_variability_rmssd_record_table r",
    "blood_oxygen": f"select {APP}, time, percentage from oxygen_saturation_record_table r",
    "breathing": f"select {APP}, time, rate from respiratory_rate_record_table r",
    "steps": f"select {APP}, start_time, {DAY.format('start_time', 'start_zone_offset')}, count from steps_record_table r",
    "energy": f"""select {APP}, start_time, {DAY.format('start_time', 'start_zone_offset')}, energy / 1000
        from total_calories_burned_record_table r""",
    "resting_hr": f"""select {DAY.format('time', 'zone_offset')}, beats_per_minute
        from resting_heart_rate_record_table order by time""",
}


class BadExport(Exception):
    """The export can't be used, and nothing was imported. The message says why."""


def _stage_line(start: int, end: int, stages: list[tuple]) -> str:
    """The night as one letter per 5 minutes: a awake, l light, d deep, r REM, s asleep (kind unknown)."""
    letters = {1: "a", 3: "a", 7: "a", 2: "s", 4: "l", 5: "d", 6: "r"}
    line = ""
    for middle in range(start + 150_000, end, 300_000):
        line += next((letters.get(kind, "s") for a, b, kind in stages if a <= middle < b), "a")
    return line if stages else ""


def _read(path: Path) -> tuple[dict[str, list[tuple]], list[str]]:
    """Check the export, then read only the tables this project uses."""
    if not zipfile.is_zipfile(path):
        raise BadExport(f"{path.name} is not a zip file.")
    with tempfile.TemporaryDirectory(dir=history.db_file().parent) as tmp:
        copy = Path(tmp) / EXPORT_NAME
        try:
            with zipfile.ZipFile(path) as z:
                if z.getinfo(EXPORT_NAME).file_size > MAX_BYTES:
                    raise BadExport("The export is far bigger than expected.")
                with z.open(EXPORT_NAME) as src, copy.open("wb") as dst:
                    while chunk := src.read(1 << 20):
                        dst.write(chunk)
            with closing(sqlite3.connect(copy.as_uri() + "?mode=ro", uri=True)) as db:
                db.execute("pragma trusted_schema = off")
                if db.execute("pragma quick_check").fetchone()[0] != "ok":
                    raise BadExport("The export is damaged.")
                tables, missing = {}, []
                for table, sql in QUERIES.items():
                    try:
                        tables[table] = db.execute(sql).fetchall()
                    except sqlite3.OperationalError as e:
                        if "no such" not in str(e):
                            raise
                        # Android versions differ in which tables and columns they export.
                        tables[table] = []
                        missing.append(table)
                stages: dict[int, list[tuple]] = {}
                if tables["sleep"]:
                    for parent, *stage in db.execute(
                            "select parent_key, stage_start_time, stage_end_time, stage_type from sleep_stages_table"):
                        stages.setdefault(parent, []).append(tuple(stage))
                # Swap each night's row number for its timeline.
                tables["sleep"] = [(*s[:-1], _stage_line(s[1], s[2], stages.get(s[-1], []))) for s in tables["sleep"]]
                return tables, missing
        except KeyError:
            raise BadExport(f"{path.name} has no {EXPORT_NAME} inside, so it is not a Health Connect export.") from None
        except (zipfile.BadZipFile, sqlite3.DatabaseError, EOFError) as e:
            raise BadExport(f"The export could not be read ({e}).") from None


def import_export(path: Path) -> str:
    """Import one export. Returns a line about what happened, or raises BadExport."""
    path = path.expanduser()
    if not path.is_file():
        raise BadExport(f"There is no file at {path}.")
    target = history.db_file()
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    with closing(sqlite3.connect(target, timeout=30)) as db:
        db.executescript(SCHEMA)
        if db.execute("select 1 from meta where key = 'export_sha256' and value = ?", (digest,)).fetchone():
            return "This export is already imported."
        tables, missing = _read(path)
        dated = {t: rows for t, rows in tables.items() if t != "resting_hr" and rows}
        if not any(dated.get(t) for t in ("sleep", "workouts", "heart_rate", "steps")):
            raise BadExport("The export has no sleep, heart rate, steps or workouts in it.")
        # In every dated table, column 0 is the app and column 1 the time.
        newest = max(row[1] for rows in dated.values() for row in rows)
        known = int((db.execute("select value from meta where key = 'newest_ms'").fetchone() or [0])[0])
        if newest < known:
            raise BadExport("This export is older than the data already imported.")
        with db:  # one transaction: either everything is imported or nothing is
            for table, rows in dated.items():
                key = "start_ms" if table in ("sleep", "workouts") else "ms"
                first: dict[str, int] = {}
                for app, ms, *_ in rows:
                    first[app] = min(ms, first.get(app, ms))
                # From an app's first record on, the export is the truth. Its older history stays.
                db.executemany(f"delete from {table} where app = ? and {key} >= ?", first.items())
                db.executemany(f"insert or replace into {table} values ({','.join('?' * len(rows[0]))})", rows)
            db.executemany("insert or replace into resting_hr values (?, ?)", tables["resting_hr"])
            db.executemany("insert or replace into meta values (?, ?)", [
                ("export_sha256", digest), ("newest_ms", str(newest)),
                ("last_import", datetime.now().isoformat(" ", "minutes")),
                ("not_in_export", ", ".join(missing) or "nothing"),
            ])
    return "Imported the new export."


_lock = threading.Lock()
_seen: dict[Path, tuple] = {}


def refresh() -> str | None:
    """Import the file at HEALTH_CONNECT_EXPORT if it changed. Returns a problem to mention, or None."""
    chosen = os.environ.get("HEALTH_CONNECT_EXPORT")
    if not chosen:
        return None
    path = Path(chosen).expanduser()
    with _lock:
        try:
            info = path.stat()
        except OSError:
            return f"There is no export at {path}, so this may be older data."
        stamp = (info.st_mtime_ns, info.st_size)
        if _seen.get(path, (None,))[0] != stamp:
            problem = None
            try:
                import_export(path)
            except (BadExport, OSError, sqlite3.Error) as e:
                problem = f"The newest export was not imported: {e}"
            _seen[path] = (stamp, problem)
        return _seen[path][1]
