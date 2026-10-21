"""Dynasty data shared by the monthly Dynasty Outlook, the recap's dynasty note, and the trade tool."""

from __future__ import annotations

import re

from .analysis.dynasty import TeamAssets, build_assets, league_notes, outlook
from .models import LeagueInfo, Team
from .providers.base import Provider
from .report_common import league_facts
from .season import as_of, ordered, started_weeks
from .model.value import roster_counts
from .values import load_values


def dynasty_assets(
    provider: Provider, dynasty: bool | None = None, source: str = "fantasycalc"
) -> tuple[LeagueInfo, dict[str, Team], dict[str, TeamAssets]]:
    """Every team's players and future picks with values (shared with the trade tool), from the
    market (FantasyCalc) or our model (`source`). Redraft leagues (`dynasty` False) get
    this-season values instead of dynasty values."""
    info = provider.info()
    dynasty = info.dynasty if dynasty is None else dynasty
    schedule = provider.schedule()
    through = max(started_weeks(schedule, info.current_week), default=0)
    teams = {t.id: t for t in as_of(provider.teams(), schedule, min(through, info.reg_season_weeks), info.median_wins)}
    # Next year's pick lands early for a bad team; before any games, every team is unknown.
    rank = {t.id: i for i, t in enumerate(ordered(list(teams.values())), 1)} if through else {}
    rosters = provider.rosters()
    book = load_values(info, len(teams), provider.cache, dynasty=dynasty, source=source, rostered=roster_counts(rosters))
    assets = build_assets(teams, rosters, provider.future_picks(), book, rank, next_draft=info.season + 1)
    return info, teams, assets


VALUES_NOTE = {
    "fantasycalc": "Values are FantasyCalc's crowd-sourced dynasty trade values (bigger = more valuable).",
    "model": "Values are our own model's: projected points above replacement this season and the next four, "
             "aged on real career curves (bigger = more valuable; there are no 30-day trends).",
}


HIDDEN_VALUE_KEYS = ("player_value", "pick_value", "future_value", "win_now_value", "young_value", "aging_value",
                     "value_trend_30d", "position_value", "value_in_3_years")
PUBLIC_NOTE = ("Player values are deliberately not included: never quote a player's value or trade value. "
               "Talk about ranks, 0-100 scores, ages and whether players or rosters are trending up or down. "
               "future_score/win_now_score are 0-100 vs the league's best team.")


def _trend(n: float) -> str:
    return "trending up" if n > 0 else "trending down" if n < 0 else "steady"


def _plain(label: str) -> str:
    """'Name (POS, 25), 1234' or 'Pick: 800' without the number after the label."""
    return re.sub(r"[,:]\s*\+?-?\d+$", "", re.sub(r", value \d+$", "", label))


def public_outlook(rows: list[dict]) -> list[dict]:
    """The team outlook without any value numbers, for posts the whole league reads."""
    out = []
    for r in rows:
        d = {k: v for k, v in r.items() if k not in HIDDEN_VALUE_KEYS}
        d["roster_trend_30d"] = _trend(r.get("value_trend_30d", 0))
        d["pick_count"] = len(r.get("picks", []))
        d["top_assets"] = [re.sub(r", \d+\)$", ")", a) for a in r.get("top_assets", [])]
        d["picks"] = [_plain(x) for x in r.get("picks", [])]
        out.append(d)
    return out


def public_notes(notes: dict, assets=None) -> dict:
    """League notes with trends in words instead of value numbers."""
    out = {k: [_plain(x) for x in v] for k, v in notes.items() if k in ("top_young_players",)}
    for k, word in (("value_risers_30d", "trending up"), ("value_fallers_30d", "trending down")):
        if notes.get(k):
            out[k.replace("value_", "")] = [f"{_plain(x)}, {word}" for x in notes[k]]
    if notes.get("most_draft_capital"):
        out["most_draft_capital"] = [x.split(":")[0] for x in notes["most_draft_capital"]]
    return out


def dynasty_facts(provider: Provider, week: int, source: str = "fantasycalc") -> dict:
    info, teams, assets = dynasty_assets(provider, dynasty=True, source=source)
    return {
        "report": "dynasty",
        "league": league_facts(info, week=week, teams=len(teams), superflex=info.superflex, ppr=info.ppr),
        "values_note": PUBLIC_NOTE,
        "outlook": public_outlook(outlook(assets, info.starter_slots)),
        "league_notes": public_notes(league_notes(assets)),
    }


def add_dynasty_watch(provider: Provider, facts: dict, source: str = "fantasycalc") -> None:
    """A couple of value movers for the weekly recap; never fails the recap."""
    try:
        notes = league_notes(dynasty_assets(provider, dynasty=True, source=source)[2], top=3)
    except Exception:
        return
    facts["dynasty_watch"] = public_notes(notes)
