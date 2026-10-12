"""Turns provider data into a JSON-able 'facts' dict for one report."""

from __future__ import annotations

from dataclasses import replace
from statistics import mean

from .analysis.draft import draft_facts
from .analysis.playoffs import playoff_odds
from .analysis.power import power_rankings
from .analysis.weekly import awards, game_summaries, injured_starters, results_by_team, streak
from .models import LeagueInfo, Matchup, Team, Transaction
from .providers.base import Provider


def _week_started(schedule: list[Matchup], week: int) -> bool:
    return any(m.started for m in schedule if m.week == week)


def default_week(report: str, info: LeagueInfo, schedule: list[Matchup]) -> int:
    """Recap the most recent week with scores; preview the next unplayed week."""
    cur = info.current_week
    started = _week_started(schedule, cur)
    if report == "recap":
        return cur if started else max(cur - 1, 1)
    return cur + 1 if started else cur


def latest_started_week(info: LeagueInfo, schedule: list[Matchup]) -> int:
    weeks = [m.week for m in schedule if m.started and m.week <= info.current_week]
    return max(weeks, default=0)


def past_weeks(info: LeagueInfo, schedule: list[Matchup]) -> list[int]:
    """Weeks before the current one that have scores, i.e. safely finished."""
    return sorted({m.week for m in schedule if m.started and m.week < info.current_week})


def median_results(results, last_week: int) -> dict[str, list[str]]:
    """Extra W/L per week vs the league median (top half of scores wins)."""
    by_week: dict[int, list[tuple[str, float]]] = {}
    for tid, hist in results.items():
        for r in hist:
            if r.week <= last_week:
                by_week.setdefault(r.week, []).append((tid, r.score))
    out: dict[str, list[str]] = {}
    for scores in by_week.values():
        ranked = sorted(scores, key=lambda x: x[1], reverse=True)
        half = len(ranked) // 2
        for i, (tid, _) in enumerate(ranked):
            out.setdefault(tid, []).append("W" if i < half else "L")
    return out


def as_of(teams: list[Team], results, last_week: int, median_wins: bool = False) -> list[Team]:
    """Team records rebuilt from game scores through `last_week` (regular season only).

    Used for every report, so records never depend on when the platform finishes
    "processing" a week, and past-week reports don't leak later results.
    """
    medians = median_results(results, last_week) if median_wins else {}
    out = []
    for t in teams:
        hist = [r for r in results.get(t.id, []) if r.week <= last_week]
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


def _standings(teams: list[Team], results) -> list[dict]:
    ordered = sorted(teams, key=lambda t: (t.wins + 0.5 * t.ties, t.points_for), reverse=True)
    return [
        {
            "rank": i,
            "team": t.name,
            "owner": t.owner,
            "record": t.record,
            "points_for": round(t.points_for, 2),
            "points_against": round(t.points_against, 2),
            "streak": streak(results.get(t.id, [])),
        }
        for i, t in enumerate(ordered, 1)
    ]


def _describe(tx: Transaction, teams: dict[str, Team]) -> str:
    name = lambda tid: teams[tid].name if tid in teams else "?"  # noqa: E731
    if tx.kind == "trade":
        parts = []
        for tid in tx.team_ids:
            got = [p for p, t in tx.adds if t == tid]
            parts.append(f"{name(tid)} gets {', '.join(got) or 'nothing'}")
        return "TRADE: " + "; ".join(parts)
    out = []
    for tid in tx.team_ids or {t for _, t in tx.adds + tx.drops}:
        adds = [p for p, t in tx.adds if t == tid]
        drops = [p for p, t in tx.drops if t == tid]
        s = name(tid)
        if adds:
            s += f" added {', '.join(adds)}"
        if drops:
            s += f"{',' if adds else ''} dropped {', '.join(drops)}"
        if tx.bid:
            s += f" (${tx.bid} FAAB)"
        out.append(s)
    return "; ".join(out)


def _upcoming(matchups: list[Matchup], teams: dict[str, Team], results, power: dict[str, dict]) -> list[dict]:
    rows = []
    for m in matchups:
        if not m.away:
            continue
        g = {}
        for key, side in (("home", m.home), ("away", m.away)):
            t = teams[side.team_id]
            hist = results.get(t.id, [])
            g[key] = {
                "team": t.name,
                "owner": t.owner,
                "record": t.record,
                "streak": streak(hist),
                "avg_score": round(mean(r.score for r in hist), 1) if hist else None,
                "power_rank": power.get(t.name, {}).get("rank"),
            }
            if side.projected:
                g[key]["projected"] = round(side.projected, 1)
        g["playoff"] = m.is_playoff
        rows.append(g)
    return rows


def build_facts(
    provider: Provider,
    report: str,
    week: int | None = None,
    extra_context: str = "",
    reminders: list[str] | None = None,
) -> dict:
    info = provider.info()
    teams_list = provider.teams()
    if report == "draft":
        return _draft_report(provider, info, teams_list, extra_context)

    schedule = provider.schedule()
    week = week or default_week(report, info, schedule)
    through = week if report == "recap" else week - 1
    results = results_by_team(schedule, through)

    historical = through < latest_started_week(info, schedule)
    teams_list = as_of(teams_list, results, min(through, info.reg_season_weeks), info.median_wins)
    teams = {t.id: t for t in teams_list}

    power = power_rankings(teams_list, schedule, through)
    by_name = {r["team"]: r for r in power}

    facts: dict = {
        "report": report,
        "league": {
            "name": info.name,
            "platform": info.platform,
            "sport": info.sport,
            "season": info.season,
            "week": week,
            "regular_season_weeks": info.reg_season_weeks,
            "playoff_teams": info.playoff_teams,
            "scoring": info.scoring,
            "is_playoffs": week > info.reg_season_weeks,
            "weeks_left_in_regular_season": max(info.reg_season_weeks - through, 0),
        },
        "standings": _standings(teams_list, results),
        "power_rankings": power,
    }
    if historical:
        facts["league"]["historical"] = True
        facts["league"]["note"] = (
            f"This is a look-back report written after the fact, as of the end of week {through}. "
            "Only use facts up to that point."
        )

    if 1 <= through < info.reg_season_weeks:
        facts["playoff_odds"] = playoff_odds(info, teams_list, schedule, through)

    if report == "recap":
        prior = results_by_team(schedule, week - 1)
        week_games = provider.matchups(week)
        facts["games"] = game_summaries(week_games, teams)
        facts["awards"] = awards(week_games, teams, prior)
        facts["transactions"] = [_describe(t, teams) for t in provider.transactions(week)]
        next_games = [m for m in schedule if m.week == week + 1]
        facts["next_week_matchups"] = _upcoming(next_games, teams, results, by_name)
        if not historical:  # injury statuses are only known for right now
            try:
                facts["injured_starters"] = injured_starters(provider.matchups(week + 1), teams)
            except Exception:
                facts["injured_starters"] = injured_starters(week_games, teams)
    else:
        week_games = provider.matchups(week)
        facts["matchups"] = _upcoming(week_games, teams, results, by_name)
        if not historical:
            facts["injured_starters"] = injured_starters(week_games, teams)
        facts["recent_transactions"] = [_describe(t, teams) for t in provider.transactions(week)]

    if reminders and not historical:
        facts["reminders"] = reminders
    if extra_context:
        facts["commissioner_notes"] = extra_context
    return facts


def _draft_report(provider: Provider, info: LeagueInfo, teams_list: list[Team], extra_context: str) -> dict:
    draft = provider.draft()
    if draft is None or not draft.picks:
        raise LookupError("no completed draft found for this league")
    # Draft-day view: everyone is 0-0.
    teams = {t.id: replace(t, wins=0, losses=0, ties=0, points_for=0.0, points_against=0.0) for t in teams_list}
    facts = {
        "report": "draft",
        "league": {
            "name": info.name,
            "platform": info.platform,
            "sport": info.sport,
            "season": info.season,
            "regular_season_weeks": info.reg_season_weeks,
            "playoff_teams": info.playoff_teams,
            "teams": len(teams),
        },
        "draft": draft_facts(draft, teams),
    }
    if extra_context:
        facts["commissioner_notes"] = extra_context
    return facts
