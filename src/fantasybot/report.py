"""Turns provider data into a JSON-able 'facts' dict for one report."""

from __future__ import annotations

from dataclasses import replace
from statistics import mean

from .analysis.draft import draft_facts
from .analysis.playoffs import playoff_odds
from .analysis.power import power_rankings
from .analysis.weekly import (
    awards,
    game_summaries,
    injured_starters,
    lineup_blunders,
    move_impact,
    results_by_team,
    scores_by_week,
    streak,
    swing_factors,
    top_half,
)
from .models import LeagueInfo, Matchup, Team, Transaction, team_name
from .providers.base import Provider


def started_weeks(schedule: list[Matchup], up_to: int) -> list[int]:
    """Weeks <= `up_to` that have any scores."""
    return sorted({m.week for m in schedule if m.started and m.week <= up_to})


def default_week(report: str, info: LeagueInfo, schedule: list[Matchup]) -> int:
    """Recap the most recent week with scores; preview the next unplayed week."""
    cur = info.current_week
    started = cur in started_weeks(schedule, cur)
    if report == "recap":
        return cur if started else max(cur - 1, 1)
    return cur + 1 if started else cur


def resolve_week(provider: Provider, report: str, week: int | None = None) -> int | None:
    """The week a report is about (None for the draft). Cheap: finished weeks come from cache."""
    if report == "draft":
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


def _ordered(teams: list[Team]) -> list[Team]:
    return sorted(teams, key=lambda t: (t.wins + 0.5 * t.ties, t.points_for), reverse=True)


def _standings(info: LeagueInfo, raw_teams: list[Team], schedule: list[Matchup], through: int, results) -> list[dict]:
    """One table per team: record, points, streak, power rank, playoff odds, and movement since last week."""
    reg = info.reg_season_weeks
    teams = as_of(raw_teams, schedule, min(through, reg), info.median_wins)
    power = {r["team"]: r for r in power_rankings(teams, schedule, through)}
    odds = {r["team"]: r for r in playoff_odds(info, teams, schedule, through)} if 1 <= through < reg else {}
    prev_rank: dict[str, int] = {}
    prev_power: dict[str, int] = {}
    if through >= 2:
        prev = as_of(raw_teams, schedule, min(through - 1, reg), info.median_wins)
        prev_rank = {t.name: i for i, t in enumerate(_ordered(prev), 1)}
        prev_power = {r["team"]: r["rank"] for r in power_rankings(prev, schedule, through - 1)}

    rows = []
    for i, t in enumerate(_ordered(teams), 1):
        pw = power.get(t.name, {})
        row = {
            "rank": i,
            "team": t.name,
            "owner": t.owner,
            "record": t.record,
            "points_for": round(t.points_for, 2),
            "points_against": round(t.points_against, 2),
            "streak": streak(results.get(t.id, [])),
            "power_rank": pw.get("rank"),
            "all_play": pw.get("all_play"),
            "avg_score": pw.get("avg_score"),
            "last3_avg": pw.get("last3_avg"),
        }
        if t.name in prev_rank:
            row["rank_change"] = prev_rank[t.name] - i  # positive = moved up
        if t.name in prev_power and pw.get("rank"):
            row["power_change"] = prev_power[t.name] - pw["rank"]
        if t.name in odds:
            row["playoff_pct"] = odds[t.name]["playoff_pct"]
            row["top_seed_pct"] = odds[t.name]["top_seed_pct"]
        rows.append(row)
    return rows


def _describe(tx: Transaction, teams: dict[str, Team]) -> str:
    name = lambda tid: team_name(teams, tid)  # noqa: E731
    if tx.kind == "trade":
        parts = []
        for tid in tx.team_ids:
            got = [p for p, t in tx.adds + tx.picks if t == tid]
            parts.append(f"{name(tid)} gets {', '.join(got) or 'nothing'}")
        return "TRADE: " + "; ".join(parts)
    out = []
    for tid in tx.team_ids or {t for _, t in tx.adds + tx.drops}:
        adds = [p for p, t in tx.adds if t == tid]
        drops = [p for p, t in tx.drops if t == tid]
        if not adds and not drops:
            continue
        s = name(tid)
        if adds:
            s += f" added {', '.join(adds)}"
        if drops:
            s += f"{',' if adds else ''} dropped {', '.join(drops)}"
        if tx.bid:
            s += f" (${tx.bid} FAAB)"
        out.append(s)
    return "; ".join(out)


def _upcoming(matchups: list[Matchup], teams: dict[str, Team], results, standings: dict[str, dict]) -> list[dict]:
    rows = []
    for m in matchups:
        if not m.away:
            continue
        g = {}
        for key, side in m.labeled_sides:
            t = teams[side.team_id]
            hist = results.get(t.id, [])
            g[key] = {
                "team": t.name,
                "owner": t.owner,
                "record": t.record,
                "streak": streak(hist),
                "avg_score": round(mean(r.score for r in hist), 1) if hist else None,
                "power_rank": standings.get(t.name, {}).get("power_rank"),
                "playoff_pct": standings.get(t.name, {}).get("playoff_pct"),
            }
            if side.projected:
                g[key]["projected"] = round(side.projected, 1)
        g["playoff"] = m.is_playoff
        rows.append(g)
    return rows


def _league_facts(info: LeagueInfo, **extra) -> dict:
    return {
        "name": info.name,
        "platform": info.platform,
        "sport": info.sport,
        "season": info.season,
        "regular_season_weeks": info.reg_season_weeks,
        "playoff_teams": info.playoff_teams,
        **extra,
    }


def build_facts(
    provider: Provider,
    report: str,
    week: int | None = None,
    extra_context: str = "",
    reminders: list[str] | None = None,
) -> dict:
    if report == "draft":
        facts = _draft_facts(provider)
    else:
        facts = _week_facts(provider, report, resolve_week(provider, report, week), reminders)
    if extra_context:
        facts["commissioner_notes"] = extra_context
    return facts


def _week_facts(provider: Provider, report: str, week: int, reminders: list[str] | None) -> dict:
    info = provider.info()
    schedule = provider.schedule()
    through = week if report == "recap" else week - 1
    results = results_by_team(schedule, through)
    historical = through < max(started_weeks(schedule, info.current_week), default=0)

    raw_teams = provider.teams()
    teams = {t.id: t for t in as_of(raw_teams, schedule, min(through, info.reg_season_weeks), info.median_wins)}
    standings = _standings(info, raw_teams, schedule, through, results)
    by_name = {r["team"]: r for r in standings}

    facts: dict = {
        "report": report,
        "league": _league_facts(
            info,
            week=week,
            scoring=info.scoring,
            is_playoffs=week > info.reg_season_weeks,
            weeks_left_in_regular_season=max(info.reg_season_weeks - through, 0),
        ),
        "standings": standings,
    }
    if historical:
        facts["league"]["historical"] = True
        facts["league"]["note"] = (
            f"This is a look-back report written after the fact, as of the end of week {through}. "
            "Only use facts up to that point."
        )
    week_games = provider.matchups(week)
    txs = provider.transactions(week)
    moves = [_describe(t, teams) for t in txs]
    if report == "recap":
        played = [m for m in week_games if m.away and m.started]
        facts["games"] = game_summaries(week_games, teams)
        facts["awards"] = awards(week_games, teams, results_by_team(schedule, week - 1))
        facts["what_decided_each_game"] = swing_factors(played, teams)
        facts["lineup_blunders"] = lineup_blunders(played, teams)
        facts["transactions"] = moves
        facts["roster_move_impact"] = move_impact(txs, week_games, teams)
        facts["next_week_matchups"] = _upcoming([m for m in schedule if m.week == week + 1], teams, results, by_name)
        lineups_for_injuries = lambda: provider.matchups(week + 1)  # noqa: E731
    else:
        facts["matchups"] = _upcoming(week_games, teams, results, by_name)
        facts["recent_transactions"] = moves
        lineups_for_injuries = lambda: week_games  # noqa: E731

    if not historical:  # injury statuses and reminders only make sense for right now
        try:
            facts["injured_starters"] = injured_starters(lineups_for_injuries(), teams)
        except Exception:
            facts["injured_starters"] = injured_starters(week_games, teams)
        if reminders:
            facts["reminders"] = reminders
    return facts


def _draft_facts(provider: Provider) -> dict:
    draft = provider.draft()
    if draft is None or not draft.picks:
        raise LookupError("no completed draft found for this league")
    info = provider.info()
    teams = {t.id: t for t in as_of(provider.teams(), [], 0)}  # draft day: everyone 0-0
    return {
        "report": "draft",
        "league": _league_facts(info, teams=len(teams)),
        "draft": draft_facts(draft, teams),
    }
