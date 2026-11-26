"""Where a season stands: which weeks are played, and records rebuilt from scores."""

from __future__ import annotations

from dataclasses import replace

from .analysis.weekly import results_by_team, scores_by_week, top_half
from .history import SEASON_REPORTS
from .models import LeagueInfo, Matchup, Team
from .providers.base import Provider


def started_weeks(schedule: list[Matchup], up_to: int) -> list[int]:
    """Weeks <= `up_to` that have any scores."""
    return sorted({m.week for m in schedule if m.started and m.week <= up_to})


def finished_weeks(schedule: list[Matchup], up_to: int) -> list[int]:
    """Weeks <= `up_to` that have scores and are over. A football week with a Wednesday or Thursday game already
    played has scores but isn't over, so it doesn't count yet (its games aren't `final` until the calendar says so)."""
    weeks = started_weeks(schedule, up_to)
    return [w for w in weeks if all(m.final for m in schedule if m.week == w)]


def default_week(report: str, info: LeagueInfo, schedule: list[Matchup]) -> int:
    """Recap the most recent finished week; preview the next unplayed week."""
    cur = info.current_week
    started = cur in started_weeks(schedule, cur)
    finished = cur in finished_weeks(schedule, cur)  # a basketball week spans days: don't recap one still in play
    if report == "recap":
        return cur if finished else max(cur - 1, 1)
    if info.sport == "nfl":  # an early game (Wednesday, Thursday) doesn't make this week's preview next week's
        return cur + 1 if finished else cur
    return cur + 1 if started else cur


def resolve_week(provider: Provider, report: str, week: int | None = None) -> int | None:
    """The week a report is about (None for once-a-season reports). Cheap: finished weeks come from cache."""
    if report in SEASON_REPORTS:
        return None
    return week or default_week(report, provider.info(), provider.schedule())


def past_weeks(info: LeagueInfo, schedule: list[Matchup]) -> list[int]:
    """Weeks before the current one that have scores, i.e. safely finished."""
    return started_weeks(schedule, info.current_week - 1)


def as_of(teams: list[Team], schedule: list[Matchup], last_week: int, median_wins: bool = False) -> list[Team]:
    """Team records rebuilt from game scores through `last_week` (regular season only).

    Used for every report, so records never depend on when the platform finishes
    "processing" a week, and past-week reports don't leak later results.
    With last_week=0 this gives everyone a clean 0-0 (draft day).
    """
    results = results_by_team(schedule, last_week)
    medians: dict[str, list[str]] = {}
    if median_wins:
        for scores in scores_by_week(schedule, last_week).values():
            winners = top_half(scores)
            for tid in scores:
                medians.setdefault(tid, []).append("W" if tid in winners else "L")
    out = []
    for t in teams:
        hist = results.get(t.id, [])
        outcomes = [r.outcome for r in hist] + medians.get(t.id, [])
        out.append(
            replace(
                t,
                wins=outcomes.count("W"),
                losses=outcomes.count("L"),
                ties=outcomes.count("T"),
                points_for=round(sum(r.score for r in hist), 2),
                points_against=round(sum(r.opp_score for r in hist), 2),
            )
        )
    return out


def ordered(teams: list[Team]) -> list[Team]:
    return sorted(teams, key=lambda t: (t.wins + 0.5 * t.ties, t.points_for), reverse=True)
