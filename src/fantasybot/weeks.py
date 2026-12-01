"""Which real-world time window belongs to which fantasy week.

Platforms file transactions under their own week numbers ("legs" on Sleeper,
scoring periods on ESPN) that don't line up with game weeks: e.g. Sleeper puts
a Tuesday trade made *after* week 2's games under leg 2. To report each move in
the week it actually affected, moves are bucketed by timestamp instead.

NFL weeks run Tuesday -> Tuesday. Kickoff is the Thursday after Labor Day (first
Monday of September); week N ends the Tuesday after its Monday night game. A
12:00 UTC cutoff sits safely after Monday night games end.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone


def nfl_season(today: date | None = None) -> int:
    """The NFL season a date belongs to: a season runs into the next January and February."""
    today = today or date.today()
    return today.year if today.month >= 3 else today.year - 1


def nfl_kickoff(season: int) -> datetime:
    sept1 = datetime(season, 9, 1, tzinfo=timezone.utc)
    labor_day = sept1 + timedelta(days=(0 - sept1.weekday()) % 7)  # first Monday
    return labor_day + timedelta(days=3)  # Thursday


def nfl_week_end_ms(season: int, week: int) -> float:
    """Epoch ms when week `week` is over (Tuesday 12:00 UTC after its games). Week 0 = -inf."""
    if week <= 0:
        return float("-inf")
    end = nfl_kickoff(season) + timedelta(days=5 + 7 * (week - 1), hours=12)
    return end.timestamp() * 1000


def nfl_games_over(season: int, week: int, now: datetime | None = None) -> bool:
    """True once every game of NFL week `week` is over: the Tuesday 06:00 UTC after it, which is after Monday night's
    game and before the Tuesday recap run. Until then a week with a few scores (a Wednesday or Thursday game) is
    still being played, so its partial scores must not count as results."""
    if season < 1 or week < 1:
        return True  # no real calendar (mock leagues, calibration)
    return (now or datetime.now(timezone.utc)) >= nfl_games_over_at(season, week)


def nfl_games_over_at(season: int, week: int) -> datetime:
    """When every game of NFL week `week` is over: the Tuesday 06:00 UTC after it."""
    return nfl_kickoff(season) + timedelta(days=5 + 7 * (week - 1), hours=6)


def in_nfl_week(timestamp_ms: float | None, season: int, week: int) -> bool:
    """True if a move made at `timestamp_ms` belongs to `week` (after the previous week ended, before this one did)."""
    if timestamp_ms is None:
        return True
    return nfl_week_end_ms(season, week - 1) <= timestamp_ms < nfl_week_end_ms(season, week)
