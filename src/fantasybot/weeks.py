"""Which real-world time window belongs to which fantasy week."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone


def nfl_season(today: date) -> int:
    """The NFL season a day belongs to: from March on, that year's."""
    return today.year if today.month >= 3 else today.year - 1


def nfl_kickoff(season: int) -> datetime:
    sept1 = datetime(season, 9, 1, tzinfo=timezone.utc)
    labor_day = sept1 + timedelta(days=(0 - sept1.weekday()) % 7)
    return labor_day + timedelta(days=3)


def nfl_week_end_ms(season: int, week: int) -> float:
    """Epoch ms when week `week` is over (Tuesday 12:00 UTC after its games)."""
    if week <= 0:
        return float("-inf")
    end = nfl_kickoff(season) + timedelta(days=5 + 7 * (week - 1), hours=12)
    return end.timestamp() * 1000


def nfl_games_end(season: int, week: int) -> datetime:
    """When every game of NFL week `week` is over (Tuesday 06:00 UTC, after Monday night)."""
    return nfl_kickoff(season) + timedelta(days=5 + 7 * (week - 1), hours=6)


def nfl_games_over(season: int, week: int, now: datetime | None = None) -> bool:
    """True once every game of NFL week `week` is over."""
    if season < 1 or week < 1:
        return True
    return (now or datetime.now(timezone.utc)) >= nfl_games_end(season, week)


def in_nfl_week(timestamp_ms: float | None, season: int, week: int) -> bool:
    """True if a move made at `timestamp_ms` belongs to `week` (after the previous week ended, before this one did)."""
    if timestamp_ms is None:
        return True
    return nfl_week_end_ms(season, week - 1) <= timestamp_ms < nfl_week_end_ms(season, week)
