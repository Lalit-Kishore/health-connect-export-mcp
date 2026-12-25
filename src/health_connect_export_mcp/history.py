"""Reads the local history (history.db) that importer.py fills. Nothing here changes any data."""

import os
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from statistics import fmean

# Android's ExerciseSessionType codes:
# https://developer.android.com/reference/android/health/connect/datatypes/ExerciseSessionType
WORKOUT_NAMES = {
    1: "badminton", 2: "baseball", 3: "basketball", 4: "cycling", 5: "indoor cycling", 6: "boot camp",
    7: "boxing", 8: "calisthenics", 9: "cricket", 10: "dancing", 11: "exercise class", 12: "fencing",
    13: "American football", 14: "Australian football", 15: "frisbee", 16: "golf", 17: "guided breathing",
    18: "gymnastics", 19: "handball", 20: "HIIT", 21: "hiking", 22: "ice hockey", 23: "ice skating",
    24: "martial arts", 25: "paddling", 26: "paragliding", 27: "pilates", 28: "racquetball",
    29: "rock climbing", 30: "roller hockey", 31: "rowing", 32: "rugby", 33: "running",
    34: "treadmill running", 35: "sailing", 36: "scuba diving", 37: "skating", 38: "skiing",
    39: "snowboarding", 40: "snowshoeing", 41: "soccer", 42: "softball", 43: "squash",
    44: "stair climbing", 45: "strength training", 46: "stretching", 47: "surfing",
    48: "open water swimming", 49: "pool swimming", 50: "table tennis", 51: "tennis", 52: "volleyball",
    53: "walking", 54: "water polo", 55: "weightlifting", 56: "wheelchair", 57: "yoga",
    58: "other workout", 59: "stair machine", 60: "elliptical", 61: "rowing machine",
}
MINUTE = 60_000


class NoData(Exception):
    """There is nothing to show. The message is safe to show to the user."""


def db_file() -> Path:
    """Where the history lives. Set HEALTH_CONNECT_HISTORY to keep it somewhere else."""
    chosen = os.environ.get("HEALTH_CONNECT_HISTORY")
    return Path(chosen).expanduser() if chosen else Path.home() / ".health-connect-export-mcp" / "history.db"


def connect() -> sqlite3.Connection:
    if not db_file().exists():
        raise NoData(
            "No health data has been imported yet. Set HEALTH_CONNECT_EXPORT to the path of the "
            "Health Connect export (a .zip), or run: health-connect-export-mcp import <the zip>"
        )
    db = sqlite3.connect(db_file().absolute().as_uri() + "?mode=ro", uri=True, timeout=30)
    db.row_factory = sqlite3.Row
    return db


def parse_day(day: str) -> str:
    try:
        return date.fromisoformat(day.strip()).isoformat()
    except ValueError:
        raise NoData(f"{day!r} is not a date. Use YYYY-MM-DD, like 2026-03-14.") from None


def days_between(start: str, end: str, most: int = 100) -> list[str]:
    first, last = date.fromisoformat(parse_day(start)), date.fromisoformat(parse_day(end))
    if last < first:
        raise NoData(f"The start {first} is after the end {last}.")
    if (last - first).days >= most:
        raise NoData(f"Ask for at most {most} days at a time.")
    return [(first + timedelta(n)).isoformat() for n in range((last - first).days + 1)]


def coverage(db: sqlite3.Connection) -> dict:
    """The first and last day with any data, and which apps it came from."""
    tables = ("heart_rate", "steps", "sleep", "workouts")
    spans = [db.execute(f"select min(day), max(day) from {t}").fetchone() for t in tables]
    apps = {r[0] for t in tables for r in db.execute(f"select distinct app from {t}")}
    newest = db.execute("select local from heart_rate order by ms desc limit 1").fetchone()
    return {
        "first_day": min((s[0] for s in spans if s[0]), default=None),
        "last_day": max((s[1] for s in spans if s[1]), default=None),
        "newest_heart_rate": newest and newest[0],
        "source_apps": sorted(apps),
        **dict(db.execute("select key, value from meta where key in ('last_import', 'not_in_export')").fetchall()),
    }


def _mean(db: sqlite3.Connection, sql: str, args: tuple, digits: int = 0):
    value = db.execute(sql, args).fetchone()[0]
    if value is None:
        return None
    return round(value, digits) if digits else round(value)


def _overlap(a, b) -> int:
    return max(0, min(a["end_ms"], b["end_ms"]) - max(a["start_ms"], b["start_ms"]))


def _length(row) -> int:
    return row["end_ms"] - row["start_ms"]


def _joined(sessions: list) -> list[dict]:
    """Some devices save one night as many short sessions. Join an app's sessions that are under an hour apart."""
    nights: list[dict] = []
    for s in sessions:  # sorted by app, then start
        last = nights[-1] if nights else None
        if not last or s["app"] != last["app"] or s["nap"] or last["nap"] or s["start_ms"] - last["end_ms"] > 60 * MINUTE:
            nights.append(dict(s))
        elif s["end_ms"] > last["end_ms"]:
            gap = max(0, s["start_ms"] - last["end_ms"])
            for part in ("asleep_ms", "deep_ms", "rem_ms", "light_ms", "awake_ms"):
                last[part] += s[part]
            last["awake_ms"] += gap
            if last["stages"] and s["stages"]:
                last["stages"] += "a" * round(gap / (5 * MINUTE)) + s["stages"]
            else:
                last["stages"] = ""
            last.update(end_ms=s["end_ms"], wake=s["wake"], day=s["day"])
    return nights


def main_sleep(db: sqlite3.Connection, day: str) -> tuple:
    """The night that ended on this day, and the minutes slept outside it (naps, or a second sleep)."""
    around = [(date.fromisoformat(day) + timedelta(n)).isoformat() for n in (-1, 0, 1)]
    rows = db.execute("select * from sleep where day in (?, ?, ?) order by app, start_ms", around).fetchall()
    sessions = [s for s in _joined(rows) if s["day"] == day]
    nights = [s for s in sessions if not s["nap"]]
    night = max(nights, key=_length, default=None)
    if night:
        # Two apps can record the same night. Prefer the one that knows the sleep stages.
        same = [s for s in nights if _overlap(s, night) > _length(night) / 2]
        night = max(same, key=lambda s: (bool(s["stages"]), _length(s)))
    others = [s for s in sessions if s is not night and (not night or (s["app"] == night["app"] and not _overlap(s, night)))]
    return night, sum(s["asleep_ms"] for s in others) // MINUTE or None


def sleep(db: sqlite3.Connection, day: str) -> dict | None:
    night, _ = main_sleep(db, day)
    if night is None:
        return None
    span = (night["start_ms"], night["end_ms"])
    staged = bool(night["stages"])
    return {
        "hours": round(night["asleep_ms"] / 3_600_000, 1),
        "asleep_min": night["asleep_ms"] // MINUTE,
        "deep_min": night["deep_ms"] // MINUTE if staged else None,
        "rem_min": night["rem_ms"] // MINUTE if staged else None,
        "light_min": night["light_ms"] // MINUTE if staged else None,
        "awake_min": night["awake_ms"] // MINUTE if staged else None,
        "fell_asleep": night["bed"],
        "woke_up": night["wake"],
        "stages_5min": night["stages"] or None,
        "hrv_ms": _mean(db, "select avg(value) from hrv where ms between ? and ?", span),
        "blood_oxygen_pct": _mean(db, "select avg(value) from blood_oxygen where ms between ? and ?", span),
        "blood_oxygen_low_pct": _mean(db, "select min(value) from blood_oxygen where ms between ? and ?", span),
        "breaths_per_min": _mean(db, "select avg(value) from breathing where ms between ? and ?", span, 1),
    }


def workouts(db: sqlite3.Connection, day: str) -> list[dict]:
    """Workouts that started on this day. Ones under a minute are false starts, so skip them."""
    kept = []
    rows = db.execute("select * from workouts where day = ? and end_ms - start_ms >= ?", (day, MINUTE)).fetchall()
    for w in sorted(rows, key=_length, reverse=True):
        # Two apps can record the same workout. Keep the longer one.
        if not any(k["app"] != w["app"] and _overlap(k, w) > _length(w) / 2 for k in kept):
            kept.append(w)
    found = []
    for w in sorted(kept, key=lambda w: w["start_ms"]):
        avg_hr, max_hr = db.execute(
            "select avg(bpm), max(bpm) from heart_rate where ms between ? and ?", (w["start_ms"], w["end_ms"])
        ).fetchone()
        found.append({
            "type": WORKOUT_NAMES.get(w["type"], f"workout (code {w['type']})"),
            "start": w["start"],
            "minutes": round(_length(w) / MINUTE),
            "kcal": w["kcal"] and round(w["kcal"]),
            "avg_hr": avg_hr and round(avg_hr),
            "max_hr": max_hr,
            "km": w["km"] and round(w["km"], 2),
        })
    return found


def _busiest_app(db: sqlite3.Connection, table: str, column: str, day: str):
    """A phone and a watch both count your steps. Adding them up would count every step twice,
    so take the day from whichever app recorded the most."""
    row = db.execute(f"select sum({column}) n from {table} where day = ? group by app order by n desc limit 1", (day,)).fetchone()
    return row and row[0] and round(row[0])


def heart_rate_by_hour(db: sqlite3.Connection, day: str) -> list[sqlite3.Row]:
    return db.execute(
        "select cast(substr(local, 12, 2) as int) hour, avg(bpm) avg, min(bpm) low, max(bpm) high "
        "from heart_rate where day = ? group by 1 order by 1", (day,)).fetchall()


def resting_hr(db: sqlite3.Connection, day: str) -> int | None:
    row = db.execute("select bpm from resting_hr where day = ?", (day,)).fetchone()
    return row and row[0]


def summary(db: sqlite3.Connection, day: str, last_day: str) -> dict | None:
    """Everything recorded on one day, or None if there is nothing."""
    hr = db.execute("select avg(bpm), min(bpm), max(bpm) from heart_rate where day = ?", (day,)).fetchone()
    hours = {r["hour"]: round(r["avg"]) for r in heart_rate_by_hour(db, day)}
    result = {
        "date": day,
        "sleep": sleep(db, day),
        "other_sleep_min": main_sleep(db, day)[1],
        "resting_hr": resting_hr(db, day),
        "heart_rate": hr[0] and {"avg": round(hr[0]), "min": hr[1], "max": hr[2]},
        "hr_by_hour": [hours.get(h) for h in range(24)] if hours else None,
        "steps": _busiest_app(db, "steps", "count", day),
        "recorded_kcal": _busiest_app(db, "energy", "kcal", day),
        "workouts": workouts(db, day),
    }
    if not any(result[k] for k in result if k != "date"):
        return None
    # The newest day in an export is still in progress, so its totals are too low.
    result["complete"] = day < last_day
    return result


def trends(db: sqlite3.Connection, days: list[str], last_day: str) -> dict:
    """The main numbers for each day, with averages that leave out missing and unfinished days."""
    rows = []
    for day in days:
        if s := summary(db, day, last_day):
            night = s["sleep"] or {}
            rows.append({
                "date": day,
                "sleep_hours": night.get("hours"),
                "deep_min": night.get("deep_min"),
                "hrv_ms": night.get("hrv_ms"),
                "resting_hr": s["resting_hr"],
                "steps": s["steps"],
                "workout_min": sum(w["minutes"] for w in s["workouts"]),
                "complete": s["complete"],
            })
    averages = {}
    for key in ("sleep_hours", "deep_min", "hrv_ms", "resting_hr", "steps"):
        values = [r[key] for r in rows if r["complete"] and r[key] is not None]
        averages[key] = {"average": round(fmean(values), 1), "days": len(values)} if values else None
    return {"averages": averages, "days": rows}


def report(db: sqlite3.Connection, count: int) -> dict:
    """The last few days in one piece, for when there is no AI app to ask questions one by one."""
    span = coverage(db)
    last = date.fromisoformat(span["last_day"])
    days = [(last - timedelta(n)).isoformat() for n in reversed(range(count))]
    return {
        "status": span,
        "note": f"{span['last_day']} is still in progress, so its totals are too low.",
        **trends(db, days, span["last_day"]),
        "newest_day": summary(db, span["last_day"], span["last_day"]),
        "workouts": [{"date": d, **w} for d in days for w in workouts(db, d)],
    }
