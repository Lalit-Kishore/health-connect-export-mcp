"""Calls every tool the way an AI app would, on made-up exports."""

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import timedelta

import pytest
from mcp import Client

from health_connect_export_mcp import history, importer
from health_connect_export_mcp.sample import FIRST_DAY, PHONE, WATCH, write_sample
from health_connect_export_mcp.server import mcp

LAST = "2026-03-14"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HEALTH_CONNECT_HISTORY", str(tmp_path / "private" / "history.db"))
    monkeypatch.setenv("HEALTH_CONNECT_EXPORT", str(tmp_path / "Health Connect.zip"))
    importer._seen.clear()
    return tmp_path


def export(home, more=None):
    write_sample(home / "Health Connect.zip", more)


def call(name, **args):
    async def go():
        async with Client(mcp) as client:
            r = await client.call_tool(name, args)
            return r.content[0].text if r.is_error else r.structured_content
    return asyncio.run(go())


def day(n, hour=0, minute=0):
    return FIRST_DAY + timedelta(days=n, hours=hour, minutes=minute)


def test_status(home):
    export(home)
    got = call("data_status")
    assert (got["first_day"], got["last_day"]) == ("2026-03-01", LAST)
    assert got["source_apps"] == ["com.example.phone", "com.example.watch"]
    assert got["problem"] is None and got["not_in_export"] == "nothing"


def test_day(home):
    export(home)
    got = call("get_day", day="2026-03-03")
    assert got["complete"] and len(got["workouts"]) == 1 and len(got["hr_by_hour"]) == 24
    assert set(got["sleep"]["stages_5min"]) <= set("aldr")
    assert call("get_day", day=LAST)["complete"] is False


def test_sleep_adds_up(home):
    export(home)
    s = call("get_sleep", day="2026-03-02")
    assert abs(s["deep_min"] + s["rem_min"] + s["light_min"] - s["asleep_min"]) <= 2
    assert 38 <= s["hrv_ms"] <= 66 and s["blood_oxygen_low_pct"] >= 94


def test_steps_from_two_apps_are_not_added_up(home):
    export(home)
    steps = call("get_day", day="2026-03-03")["steps"]
    with closing(history.connect()) as db:
        per_app = [r[0] for r in db.execute("select sum(count) from steps where day = '2026-03-03' group by app")]
    assert len(per_app) == 2 and steps == max(per_app)


def test_missed_night(home):
    export(home)
    assert "No night of sleep" in call("get_sleep", day="2026-03-06")
    assert call("get_day", day="2026-03-06")["sleep"] is None


def test_naps_are_separate(home):
    export(home, lambda e: e.night(WATCH, day(5, 14), [(4, 30)], title="NAP"))
    got = call("get_day", day="2026-03-06")
    assert got["sleep"] is None and got["other_sleep_min"] == 30


def test_a_night_saved_in_pieces_is_joined(home):
    def pieces(e):
        at = day(4, 22, 30)
        for kind, minutes in [(4, 60), (5, 40), (4, 90), (6, 30), (4, 100)]:
            at = e.night(PHONE, at, [(kind, minutes)]) + timedelta(minutes=2)
    export(home, pieces)
    got = call("get_sleep", day="2026-03-06")
    assert (got["asleep_min"], got["deep_min"], got["rem_min"], got["fell_asleep"]) == (320, 40, 30, "22:30")
    assert call("get_day", day="2026-03-05")["other_sleep_min"] is None


def test_same_night_from_two_apps(home):
    # The phone guesses a longer night and knows no stages.
    export(home, lambda e: e.timed("sleep_session_record_table", PHONE, day(0, 21), day(1, 9)))
    got = call("get_sleep", day="2026-03-02")
    assert got["deep_min"] and got["hours"] < 9 and got["other_sleep_min"] is None


def test_night_without_stages(home):
    export(home, lambda e: e.timed("sleep_session_record_table", PHONE, day(4, 23), day(5, 7)))
    got = call("get_sleep", day="2026-03-06")
    assert got["hours"] == 8 and got["deep_min"] is None and got["stages_5min"] is None


def test_workouts(home):
    def more(e):
        e.timed("exercise_session_record_table", WATCH, day(1, 9), day(1, 9, 30), exercise_type=999)
        e.timed("exercise_session_record_table", WATCH, day(1, 11), day(1, 11) + timedelta(seconds=20), exercise_type=45)
        e.timed("exercise_session_record_table", PHONE, day(1, 9, 5), day(1, 9, 28), exercise_type=58)
    export(home, more)
    got = call("get_workouts", start="2026-03-02", end="2026-03-02")
    assert [(w["type"], w["minutes"]) for w in got["workouts"]] == [("workout (code 999)", 30)]
    got = call("get_workouts", start="2026-03-01", end=LAST)
    assert sum(t["sessions"] for t in got["totals"].values()) == 8


def test_local_time_when_travelling(home):
    # 06:30 in a zone 9 hours ahead is still the evening before in UTC. It belongs to the local day.
    export(home, lambda e: e.timed("exercise_session_record_table", WATCH, day(3, 6, 30), day(3, 7, 10), zone=32400, exercise_type=33))
    got = call("get_workouts", start="2026-03-03", end="2026-03-04")["workouts"]
    assert [(w["date"], w["type"], w["start"]) for w in got if w["type"] == "running" and w["minutes"] == 40] == [("2026-03-04", "running", "06:30")]


def test_heart_rate_and_trends(home):
    export(home)
    assert [h["hour"] for h in call("get_heart_rate", day=LAST)["hours"]] == [f"{h:02}:00" for h in range(10)]
    got = call("get_trends", start="2026-03-01", end=LAST)
    assert len(got["days"]) == 14 and got["averages"]["steps"]["days"] == 13 and got["averages"]["sleep_hours"]["days"] == 12


@pytest.mark.parametrize("name, args, hint", [
    ("get_day", {"day": "2020-01-01"}, "2026-03-01"),
    ("get_day", {"day": "yesterday"}, "YYYY-MM-DD"),
    ("get_workouts", {"start": "2026-03-05", "end": "2026-03-01"}, "after"),
    ("get_trends", {"start": "2025-01-01", "end": LAST}, "100 days"),
])
def test_helpful_errors(home, name, args, hint):
    export(home)
    assert hint in call(name, **args)


def test_nothing_imported_yet(home):
    assert "There is no export at" in call("data_status")


def test_a_newer_export_is_picked_up_and_old_history_stays(home):
    export(home)
    before = call("get_day", day="2026-03-02")

    def rolled(e):
        cut = int((day(7) - FIRST_DAY).total_seconds() * 1000) + e.db.execute("select min(start_time) from steps_record_table").fetchone()[0]
        for table in ("steps_record_table", "sleep_session_record_table", "exercise_session_record_table", "heart_rate_record_table"):
            e.db.execute(f"delete from {table} where start_time < ?", (cut,))
        e.db.execute("delete from heart_rate_record_series_table where epoch_millis < ?", (cut,))
        for table in ("heart_rate_variability_rmssd_record_table", "oxygen_saturation_record_table", "respiratory_rate_record_table"):
            e.db.execute(f"delete from {table} where time < ?", (cut,))
        e.timed("steps_record_table", WATCH, day(14, 9), day(14, 10), count=1234)
    export(home, rolled)
    assert call("get_day", day="2026-03-15")["steps"] == 1234
    assert call("get_day", day="2026-03-02") == before
    assert call("get_day", day=LAST)["complete"] is True


def test_bad_exports_change_nothing(home):
    export(home)
    good = call("get_trends", start="2026-03-01", end=LAST)
    file = home / "Health Connect.zip"
    whole = file.read_bytes()
    broken = bytearray(whole)
    broken[len(whole) // 2:len(whole) // 2 + 200] = bytes(200)
    for bad in (whole[: len(whole) // 2], bytes(broken), b"<html>please sign in</html>"):
        file.write_bytes(bad)
        assert "was not imported" in call("data_status")["problem"]
        assert call("get_trends", start="2026-03-01", end=LAST) == good
    write_sample(file, lambda e: e.db.executescript("""
        delete from steps_record_table where start_time > (select min(start_time) + 86400000 from steps_record_table);
        delete from heart_rate_record_series_table; delete from sleep_session_record_table; delete from exercise_session_record_table;
        delete from heart_rate_variability_rmssd_record_table; delete from oxygen_saturation_record_table;
        delete from respiratory_rate_record_table; delete from total_calories_burned_record_table;"""))
    assert "older than the data" in call("data_status")["problem"]
    file.unlink()
    assert "There is no export" in call("data_status")["problem"]
    assert call("get_trends", start="2026-03-01", end=LAST) == good


def test_tables_missing_on_another_android_version(home):
    export(home, lambda e: e.db.executescript("drop table respiratory_rate_record_table; drop table resting_heart_rate_record_table"))
    assert call("data_status")["not_in_export"] == "breathing, resting_hr"
    assert call("get_sleep", day="2026-03-02")["breaths_per_min"] is None


def test_routes_are_never_kept(home):
    export(home)
    call("data_status")
    left = list((home / "private").iterdir())
    assert [f.name for f in left] == ["history.db"]
    with closing(sqlite3.connect(left[0])) as db:
        assert "12.3456" not in "\n".join(db.iterdump())


def test_the_command_line(home):
    env = {**os.environ, "HEALTH_CONNECT_HISTORY": str(home / "cli" / "history.db")}

    def run(*args):
        return subprocess.run([sys.executable, "-m", "health_connect_export_mcp", *args], env=env, capture_output=True, text=True)
    assert run("sample", str(home / "s.zip")).returncode == 0
    assert "Imported" in run("import", str(home / "s.zip")).stdout
    assert "already" in run("import", str(home / "s.zip")).stdout
    got = json.loads(run("report", str(home / "s.zip"), "--days", "7").stdout)
    assert [d["date"] for d in got["days"]] == [f"2026-03-{n:02}" for n in range(8, 15)]
    assert got["averages"]["steps"]["days"] == 6 and got["newest_day"]["complete"] is False and got["workouts"]
    wrong = run("import", str(home / "nope.zip"))
    assert wrong.returncode == 1 and "There is no file" in wrong.stderr and "Traceback" not in wrong.stderr


def test_the_report_needs_only_python(home):
    # The no-computer route runs straight from the repository, without installing the MCP library.
    code = ("import sys; sys.modules['mcp'] = None; sys.argv = ['x', 'report', sys.argv[1]]; "
            "from health_connect_export_mcp.__main__ import main; main()")
    export(home)
    done = subprocess.run([sys.executable, "-c", code, str(home / "Health Connect.zip")], capture_output=True, text=True)
    assert done.returncode == 0 and json.loads(done.stdout)["status"]["last_day"] == LAST
