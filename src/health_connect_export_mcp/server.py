"""The MCP server: six read-only tools over the local history."""

from contextlib import closing
from statistics import fmean
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import history, importer

mcp = MCPServer(
    "health-connect-export",
    instructions=(
        "The user's own health data from Android Health Connect: sleep, heart rate, steps and workouts, "
        "recorded by their watch or phone. Call data_status first if you need to know which days exist. "
        "Android writes the export at most once a day, so today is usually missing or unfinished. "
        "Health Connect has no stress score, so say so and never estimate one. "
        "This is not medical data: do not diagnose from it."
    ),
)


class _Open:
    """Opens the history, importing a newer export first. Turns our own errors into ones the AI can read."""

    def __enter__(self):
        self.problem = importer.refresh()
        try:
            self.db = history.connect()
        except history.NoData as e:
            raise ToolError(f"{self.problem} {e}" if self.problem else str(e)) from None
        self.span = history.coverage(self.db)
        return self

    def __exit__(self, *_):
        self.db.close()

    def nothing_for(self, days: str) -> ToolError:
        return ToolError(f"No data for {days}. Days run from {self.span['first_day']} to {self.span['last_day']}.")


def _day(day: str) -> str:
    try:
        return history.parse_day(day)
    except history.NoData as e:
        raise ToolError(str(e)) from None


def _days(start: str, end: str) -> list[str]:
    try:
        return history.days_between(start, end)
    except history.NoData as e:
        raise ToolError(str(e)) from None


@mcp.tool()
def data_status() -> dict[str, Any]:
    """Which days of health data exist, which apps they came from, how fresh they are, and any problem."""
    with _Open() as o:
        return {
            **o.span,
            "note": f"{o.span['last_day']} is still in progress, so its totals are too low.",
            "problem": o.problem,
        }


@mcp.tool()
def get_day(day: str) -> dict[str, Any]:
    """Everything recorded on one day (YYYY-MM-DD): sleep, heart rate, steps, workouts.

    sleep is the night that ended that morning. other_sleep_min is naps. hr_by_hour is the average for
    each hour from midnight. stages_5min is the night in 5-minute steps: a awake, l light, d deep, r REM,
    s asleep (kind unknown). recorded_kcal is only what the app recorded: some watches record just walks
    and workouts, so never call it the whole day's burn. If complete is false, the day's totals are too low.
    """
    day = _day(day)
    with _Open() as o:
        found = history.summary(o.db, day, o.span["last_day"])
        if found is None:
            raise o.nothing_for(day)
        return found


@mcp.tool()
def get_sleep(day: str) -> dict[str, Any]:
    """One night's sleep in detail. day is the date the user woke up, as YYYY-MM-DD.

    Deep, REM, light and awake are null when the app did not record sleep stages.
    """
    day = _day(day)
    with _Open() as o:
        night, other = history.sleep(o.db, day), history.main_sleep(o.db, day)[1]
    if night is None:
        raise ToolError(f"No night of sleep was recorded for {day}. The watch may not have been worn.")
    return {"date": day, **night, "other_sleep_min": other}


@mcp.tool()
def get_heart_rate(day: str) -> dict[str, Any]:
    """Heart rate through one day (YYYY-MM-DD), hour by hour, with the resting heart rate."""
    day = _day(day)
    with _Open() as o:
        hours = history.heart_rate_by_hour(o.db, day)
        if not hours:
            raise o.nothing_for(day)
        return {
            "date": day,
            "resting_hr": history.resting_hr(o.db, day),
            "hours": [{"hour": f"{h['hour']:02}:00", "avg": round(h["avg"]), "min": h["low"], "max": h["high"]} for h in hours],
        }


@mcp.tool()
def get_workouts(start: str, end: str) -> dict[str, Any]:
    """Workouts between two dates (YYYY-MM-DD, both included, at most 100 days), with heart rate and calories.

    Health Connect knows the kind of workout, such as strength training, but this server does not read
    exercises, sets or weights.
    """
    days = _days(start, end)
    with _Open() as o:
        found = [{"date": d, **w} for d in days for w in history.workouts(o.db, d)]
    totals: dict[str, dict[str, int]] = {}
    for w in found:
        t = totals.setdefault(w["type"], {"sessions": 0, "minutes": 0})
        t["sessions"] += 1
        t["minutes"] += w["minutes"]
    return {"start": days[0], "end": days[-1], "totals": totals, "workouts": found}


@mcp.tool()
def get_trends(start: str, end: str) -> dict[str, Any]:
    """Sleep, resting heart rate, HRV, steps and workout minutes for each day in a range, with averages.

    Use it to compare weeks or spot trends. Dates are YYYY-MM-DD, both included, at most 100 days.
    Averages leave out days with no reading and the day still in progress.
    """
    days = _days(start, end)
    rows = []
    with _Open() as o:
        for d in days:
            if s := history.summary(o.db, d, o.span["last_day"]):
                night = s["sleep"] or {}
                rows.append({
                    "date": d,
                    "sleep_hours": night.get("hours"),
                    "deep_min": night.get("deep_min"),
                    "hrv_ms": night.get("hrv_ms"),
                    "resting_hr": s["resting_hr"],
                    "steps": s["steps"],
                    "workout_min": sum(w["minutes"] for w in s["workouts"]),
                    "complete": s["complete"],
                })
        if not rows:
            raise o.nothing_for(f"{days[0]} to {days[-1]}")
    averages = {}
    for key in ("sleep_hours", "deep_min", "hrv_ms", "resting_hr", "steps"):
        values = [r[key] for r in rows if r["complete"] and r[key] is not None]
        averages[key] = {"average": round(fmean(values), 1), "days": len(values)} if values else None
    return {"start": days[0], "end": days[-1], "averages": averages, "days": rows}
