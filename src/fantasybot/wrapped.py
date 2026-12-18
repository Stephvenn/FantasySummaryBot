"""Facts for the end-of-season "Wrapped" post: the whole season with hindsight."""

from __future__ import annotations

from . import postseason
from .analysis.season_review import (
    appearances,
    draft_review,
    lineup_management,
    luck,
    player_awards,
    rivalries,
    schedule_swaps,
    season_highlights,
    team_cards,
    trade_review,
    waiver_review,
)
from .analysis.weekly import results_by_team
from .models import Matchup
from .providers.base import Provider
from .report_common import league_facts
from .net import log_unavailable
from .season import as_of, ordered, finished_weeks


def season_over(provider: Provider, week: int) -> bool:
    """True once `week` is the championship week (or later) and it has been played."""
    info = provider.info()
    return bool(info.final_week) and week >= info.final_week


def wrapped_facts(provider: Provider, losers: bool = False, draft_lottery: bool = False) -> dict:
    info = provider.info()
    schedule = provider.schedule()
    reg = info.reg_season_weeks
    weeks = range(1, min(info.last_week, info.current_week) + 1)
    games: list[Matchup] = [m for w in weeks for m in provider.matchups(w) if m.final]
    if not games:
        raise LookupError("no games played yet; nothing to wrap up")
    played_through = max(finished_weeks(schedule, reg), default=0)
    raw_teams = provider.teams()
    teams = {t.id: t for t in as_of(raw_teams, schedule, played_through, info.median_wins)}
    final_rank = {t.id: i for i, t in enumerate(ordered(info, list(teams.values()), schedule, played_through), 1)}
    results = results_by_team(schedule, played_through)
    txs = [(w, tx) for w in weeks for tx in provider.transactions(w)]
    apps = appearances(games)
    try:
        champion = provider.champion()
    except Exception as e:
        log_unavailable("champion", e)
        champion = None
    # The bot's own brackets: the champion when the platform has none yet, and last place, which only the Toilet Bowl decides.
    brs = []
    if info.sport == "nfl" and info.playoff_teams and info.reg_season_weeks < info.last_week:
        brs = postseason.brackets(provider, info, raw_teams, schedule, losers, info.last_week)
    if champion not in teams and brs and brs[0].end:
        champion = brs[0].end.team
    last_place = brs[1].end.team if len(brs) > 1 and brs[1].end else None
    try:
        draft = provider.draft()
    except Exception as e:
        log_unavailable("draft", e)
        draft = None

    return {
        "report": "wrapped",
        "league": league_facts(info, teams=len(teams), weeks_played=max(m.week for m in games),
                               champion=teams[champion].name if champion in teams else None,
                               last_place=teams[last_place].name if last_place in teams else None),
        "standings": [
            {"rank": final_rank[t.id], "team": t.name, "team_id": str(t.id), "record": t.record,
             "points_for": round(t.points_for, 2), "points_against": round(t.points_against, 2)}
            for t in ordered(info, list(teams.values()), schedule, played_through)
        ],
        "team_cards": team_cards(teams, final_rank, games, apps, results, champion),
        "season_highlights": season_highlights(games, teams),
        "player_awards": player_awards(apps, teams),
        "luck": luck(teams, schedule, played_through),
        "schedule_swaps": schedule_swaps(teams, schedule, played_through),
        "lineup_management": lineup_management(games, teams),
        "rivalries": rivalries(results, teams),
        "trades": trade_review(txs, apps, teams),
        "waivers": waiver_review(txs, apps, teams),
        "draft_in_hindsight": draft_review(draft, apps, teams),
    } | ({"records_note": "This league also gives a win or a loss each week for beating the weekly median. The standings count those; "
                          "luck, schedule_swaps and rivalries count head-to-head games only, so their records are smaller."}
         if info.median_wins else {}) | ({"rookie_draft_order": postseason.rookie_draft_order(
        postseason.final_standings(info, raw_teams, schedule), info.playoff_teams, champion)} if draft_lottery and brs else {})
