"""Dynasty data shared by the monthly Dynasty Outlook, the recap's dynasty note, and the trade tool."""

from __future__ import annotations

from .analysis.dynasty import TeamAssets, build_assets, league_notes, outlook
from .models import LeagueInfo, Team
from .providers.base import Provider
from .report_common import league_facts
from .season import as_of, ordered, started_weeks
from .values import load_values


def dynasty_assets(provider: Provider, dynasty: bool | None = None) -> tuple[LeagueInfo, dict[str, Team], dict[str, TeamAssets]]:
    """Every team's players and future picks with consensus values (shared with the trade tool).
    Redraft leagues (`dynasty` False) get this-season values instead of dynasty values."""
    info = provider.info()
    dynasty = info.dynasty if dynasty is None else dynasty
    schedule = provider.schedule()
    through = max(started_weeks(schedule, info.current_week), default=0)
    teams = {t.id: t for t in as_of(provider.teams(), schedule, min(through, info.reg_season_weeks), info.median_wins)}
    # Next year's pick lands early for a bad team; before any games, every team is unknown.
    rank = {t.id: i for i, t in enumerate(ordered(list(teams.values())), 1)} if through else {}
    book = load_values(info, len(teams), provider.cache, dynasty=dynasty)
    assets = build_assets(teams, provider.rosters(), provider.future_picks(), book, rank, next_draft=info.season + 1)
    return info, teams, assets


def dynasty_facts(provider: Provider, week: int) -> dict:
    info, teams, assets = dynasty_assets(provider, dynasty=True)
    return {
        "report": "dynasty",
        "league": league_facts(info, week=week, teams=len(teams), superflex=info.superflex, ppr=info.ppr),
        "values_note": "Values are FantasyCalc's crowd-sourced dynasty trade values (bigger = more valuable). "
        "future_score/win_now_score are 0-100 vs the league's best team.",
        "outlook": outlook(assets, info.starter_slots),
        "league_notes": league_notes(assets),
    }


def add_dynasty_watch(provider: Provider, facts: dict) -> None:
    """A couple of value movers for the weekly recap; never fails the recap."""
    try:
        notes = league_notes(dynasty_assets(provider, dynasty=True)[2], top=3)
    except Exception:
        return
    facts["dynasty_watch"] = {k: notes[k] for k in ("value_risers_30d", "value_fallers_30d") if notes[k]}
