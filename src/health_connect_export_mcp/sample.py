"""Writes a made-up Health Connect export, for trying the server and for the tests.

Every number is invented. The layout copies the tables of a real export that this project reads.
"""

import random
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .importer import EXPORT_NAME

WATCH, PHONE = 1, 2
FIRST_DAY = datetime(2026, 3, 1)
DAYS = 14
ZONE = 3600  # seconds ahead of UTC

_TIMED = "row_id integer primary key, app_info_id integer, start_time integer, start_zone_offset integer, end_time integer, end_zone_offset integer"
_POINT = "row_id integer primary key, app_info_id integer, time integer, zone_offset integer"
LAYOUT = f"""
create table application_info_table(row_id integer primary key, package_name text, app_name text);
create table sleep_session_record_table({_TIMED}, title text);
create table sleep_stages_table(parent_key integer, stage_start_time integer, stage_end_time integer, stage_type integer);
create table exercise_session_record_table({_TIMED}, exercise_type integer, title text, has_route integer);
create table exercise_route_table(parent_key integer, latitude real, longitude real);
create table active_calories_burned_record_table({_TIMED}, energy real);
create table total_calories_burned_record_table({_TIMED}, energy real);
create table distance_record_table({_TIMED}, distance real);
create table steps_record_table({_TIMED}, count integer);
create table heart_rate_record_table({_TIMED});
create table heart_rate_record_series_table(parent_key integer, beats_per_minute integer, epoch_millis integer);
create table heart_rate_variability_rmssd_record_table({_POINT}, heart_rate_variability_millis real);
create table oxygen_saturation_record_table({_POINT}, percentage real);
create table respiratory_rate_record_table({_POINT}, rate real);
create table resting_heart_rate_record_table({_POINT}, beats_per_minute integer);
insert into application_info_table values (1, 'com.example.watch', 'Example Watch'), (2, 'com.example.phone', 'Example Phone');
"""


def ms(local: datetime, zone: int = ZONE) -> int:
    return int((local - timedelta(seconds=zone)).replace(tzinfo=timezone.utc).timestamp() * 1000)


class Export:
    """A made-up export being filled in."""

    def __init__(self, db: sqlite3.Connection):
        self.db = db
        db.executescript(LAYOUT)

    def timed(self, table: str, app: int, start: datetime, end: datetime, zone: int = ZONE, **more) -> int:
        row = {"app_info_id": app, "start_time": ms(start, zone), "start_zone_offset": zone,
               "end_time": ms(end, zone), "end_zone_offset": zone, **more}
        return self._insert(table, row)

    def point(self, table: str, app: int, at: datetime, **more) -> int:
        return self._insert(table, {"app_info_id": app, "time": ms(at), "zone_offset": ZONE, **more})

    def _insert(self, table: str, row: dict) -> int:
        marks = ", ".join("?" * len(row))
        return self.db.execute(f"insert into {table}({', '.join(row)}) values ({marks})", tuple(row.values())).lastrowid

    def heart_rate(self, app: int, readings: list[tuple[datetime, int]]) -> None:
        parent = self.timed("heart_rate_record_table", app, readings[0][0], readings[-1][0])
        self.db.executemany("insert into heart_rate_record_series_table values (?, ?, ?)",
                            [(parent, bpm, ms(at)) for at, bpm in readings])

    def night(self, app: int, start: datetime, stages: list[tuple[int, int]], title: str | None = None) -> datetime:
        """stages is a list of (stage type, minutes). Returns when the night ended."""
        end = start + timedelta(minutes=sum(m for _, m in stages))
        parent = self.timed("sleep_session_record_table", app, start, end, title=title)
        at = start
        for kind, minutes in stages:
            after = at + timedelta(minutes=minutes)
            self.db.execute("insert into sleep_stages_table values (?, ?, ?, ?)", (parent, ms(at), ms(after), kind))
            at = after
        return end


def fill(export: Export) -> None:
    rng = random.Random(7)  # the same "random" data every time
    for n in range(DAYS):
        day = FIRST_DAY + timedelta(n)
        resting = 56 + rng.randint(-2, 3)
        if n != 5:  # one night without the watch
            bed = day - timedelta(minutes=rng.randint(20, 90))
            cycle = [(4, rng.randint(40, 55)), (5, rng.randint(12, 24)), (6, rng.randint(12, 26)), (1, rng.randint(1, 4))]
            wake = export.night(WATCH, bed, cycle * 5)
            at = bed
            while at < wake:
                export.point("heart_rate_variability_rmssd_record_table", WATCH, at, heart_rate_variability_millis=rng.uniform(38, 66))
                export.point("oxygen_saturation_record_table", WATCH, at, percentage=float(rng.randint(94, 99)))
                export.point("respiratory_rate_record_table", WATCH, at, rate=rng.uniform(13, 16))
                at += timedelta(minutes=10)
            export.point("resting_heart_rate_record_table", WATCH, wake, beats_per_minute=resting)
        last_hour = 24 if n < DAYS - 1 else 10  # the newest day is unfinished
        export.heart_rate(WATCH, [
            (day + timedelta(hours=h, minutes=m), resting + rng.randint(0, 6) + (0 if h < 7 else 18))
            for h in range(last_hour) for m in range(0, 60, 5)])
        for h in range(8, min(22, last_hour)):
            count = rng.randint(150, 900)
            start, end = day + timedelta(hours=h), day + timedelta(hours=h, minutes=40)
            export.timed("steps_record_table", WATCH, start, end, count=count)
            export.timed("steps_record_table", PHONE, start, end, count=int(count * 0.7))  # the phone counts them too
        if n % 2 == 0 and n < DAYS - 1:
            kind, km = rng.choice([(45, None), (33, 6.2), (4, 18.0)])
            start = day + timedelta(hours=18)
            end = start + timedelta(minutes=rng.randint(35, 70))
            w = export.timed("exercise_session_record_table", WATCH, start, end, exercise_type=kind, has_route=int(km is not None))
            export.timed("active_calories_burned_record_table", WATCH, start, end, energy=rng.uniform(220, 480) * 1000)
            export.timed("total_calories_burned_record_table", WATCH, start, end, energy=rng.uniform(300, 560) * 1000)
            if km:
                export.timed("distance_record_table", WATCH, start, end, distance=km * 1000)
                export.db.execute("insert into exercise_route_table values (?, 12.3456, 65.4321)", (w,))
            export.heart_rate(WATCH, [(start + timedelta(minutes=m, seconds=30), rng.randint(118, 164)) for m in range(0, 35)])


def write_sample(path: Path, more=None) -> None:
    """Write the made-up export. more(export) can add or change things before it is zipped."""
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / EXPORT_NAME
        with closing(sqlite3.connect(file)) as db:
            export = Export(db)
            fill(export)
            if more:
                more(export)
            db.commit()
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(file, EXPORT_NAME)
