"""Turns provider data into a JSON-able 'facts' dict for one report."""

from __future__ import annotations

from datetime import date
import math
from statistics import NormalDist, mean

from .analysis.draft import draft_facts
from .analysis.playoffs import clinch_status, playoff_alerts, playoff_odds
from . import postseason
from .gameday_report import gameday_facts
from .analysis.insights import fraud_alerts, lineup_efficiency, position_edges, schedule_luck
from .analysis.pickups import CLOSE_LOSS, free_agent_heroes
from .analysis.odds import game_odds
from .analysis.upsets import dark_horses, upset_watch
from .analysis.statline import last_player_needs
from .analysis.stories import preview_hooks, recap_hooks
from .analysis.power import power_rankings
from .analysis.pending import apply_pending_trades, apply_to_matchups, pending_trades
from .analysis.strength import outlook
from .analysis.weekly import (
    awards,
    game_summaries,
    injured_starters,
    lineup_blunders,
    move_impact,
    results_by_team,
    streak,
    swing_factors,
)
from .dynasty_report import add_dynasty_watch, dynasty_facts, move_analysis
from .model.project import projections
from .models import LeagueInfo, Matchup, Team, Transaction, team_name
from .providers.base import Provider
from .config import LeagueConfig
from .personal import personal_facts
from .report_common import league_facts
from .wrapped import wrapped_facts
from .season import as_of, ordered, resolve_week, finished_weeks

PLAYOFF_ODDS = ("playoff_pct", "playoff_pct_prev", "playoff_pct_scores_only", "playoff_pct_change")
SETTLED_DROPS = {"clinched": PLAYOFF_ODDS, "clinched_top_seed": (*PLAYOFF_ODDS, "top_seed_pct"), "eliminated": (*PLAYOFF_ODDS, "top_seed_pct")}


def _standings(info: LeagueInfo, teams: list[Team], prev: list[Team] | None, status: dict[str, str], schedule: list[Matchup],
               through: int, results, strength: dict | None = None) -> list[dict]:
    """One table per team: record, points, streak, power rank, playoff odds, and movement since last week (`prev` is last week's table)."""
    reg = info.reg_season_weeks
    now = {tid: sum(r.values()) / len(r) for tid, r in strength["ratio"].items()} if strength else None
    power = {r["team"]: r for r in power_rankings(teams, schedule, through, now)}
    odds = {r["team"]: r for r in playoff_odds(info, teams, schedule, through, roster=strength["ratio"] if strength else None)} if 1 <= through < reg else {}
    odds_before, odds_scores = {}, {}
    if 2 <= through < reg:
        odds_before = {r["team"]: r for r in playoff_odds(info, prev, schedule, through - 1)}
        odds_scores = {r["team"]: r for r in playoff_odds(info, teams, schedule, through)} if strength else odds
    prev_rank: dict[str, int] = {}
    prev_power: dict[str, int] = {}
    if prev:
        prev_rank = {t.name: i for i, t in enumerate(ordered(prev), 1)}
        prev_power = {r["team"]: r["rank"] for r in power_rankings(prev, schedule, through - 1)}

    rows = []
    for i, t in enumerate(ordered(teams), 1):
        pw = power.get(t.name, {})
        row = {
            "rank": i,
            "team": t.name,
            "team_id": str(t.id),
            "record": t.record,
            "points_for": round(t.points_for, 2),
            "points_against": round(t.points_against, 2),
            "streak": streak(results.get(t.id, [])),
            "power_rank": pw.get("rank"),
            "all_play": pw.get("all_play"),
            "avg_score": pw.get("avg_score"),
            "last3_avg": pw.get("last3_avg"),
        }
        row["streak_plain"] = _streak_plain(row["streak"])
        if pw.get("roster_strength_pct"):
            row["roster_strength_pct"] = pw["roster_strength_pct"]
        if t.name in prev_rank:
            row["standing_move"] = _move(prev_rank[t.name] - i, "standings")
        if t.name in prev_power and pw.get("rank"):
            row["power_change"] = prev_power[t.name] - pw["rank"]
            row["power_move"] = _move(row["power_change"], "power rank")
        if t.name in odds:
            row["playoff_pct"] = odds[t.name]["playoff_pct"]
            row["top_seed_pct"] = odds[t.name]["top_seed_pct"]
            if t.name in odds_before and t.name in odds_scores:
                row["playoff_pct_prev"] = odds_before[t.name]["playoff_pct"]
                row["playoff_pct_scores_only"] = odds_scores[t.name]["playoff_pct"]
                row["playoff_pct_change"] = round(odds_scores[t.name]["playoff_pct"] - odds_before[t.name]["playoff_pct"], 1)
        if status.get(t.id):
            row["playoff_status"] = status[t.id]
            for key in SETTLED_DROPS[status[t.id]]:
                row.pop(key, None)
        rows.append(row)
    return rows


def _roster_strength(provider: Provider, info: LeagueInfo, now_week: int, pending: list[Transaction] | None = None) -> dict | None:
    """Each team's current-roster strength for the weeks left (football); None if it can't be worked out."""
    if info.sport != "nfl" or now_week > info.reg_season_weeks:
        return None
    try:
        sides = apply_pending_trades([s for m in provider.matchups(now_week) for s in m.sides], pending or [])
        return outlook(info, sides, now_week, projections(info.ppr, provider.cache), provider.cache)
    except Exception as e:
        print(f"[strength] roster outlook unavailable: {type(e).__name__}: {e}")
        return None


def _streak_plain(streak: str) -> str:
    """'W1' -> 'won the last game', 'L3' -> 'lost 3 straight'."""
    kind, n = (streak or "")[:1], (streak or "")[1:]
    if kind not in ("W", "L") or not n.isdigit():
        return ""
    verb = "won" if kind == "W" else "lost"
    return f"{verb} the last game (not a streak)" if n == "1" else f"{verb} {n} straight"


def _move(change: int, what: str) -> str:
    return f"no change in {what}" if change == 0 else f"{'up' if change > 0 else 'down'} {abs(change)} in {what}"


def _describe(tx: Transaction, teams: dict[str, Team]) -> str:
    name = lambda tid: team_name(teams, tid)  # noqa: E731
    if tx.kind == "trade":
        parts = []
        for tid in tx.team_ids:
            got = [p for p, t in tx.adds + tx.picks if t == tid]
            parts.append(f"{name(tid)} gets {', '.join(got) or 'nothing'}")
        return ("PENDING TRADE (accepted, in review): " if tx.pending else "TRADE: ") + "; ".join(parts)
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


def _earlier_meetings(m: Matchup, teams: dict[str, Team], results) -> list[dict]:
    """The games these two teams already played this season, oldest first, as plain sentences ("A beat B 120.5 to 100.0")."""
    home, away = m.home.team_id, m.away.team_id
    out = []
    for r in results.get(home, []):
        if r.opp_id != away:
            continue
        a, b = teams[home].name, teams[away].name
        hi, lo = max(r.score, r.opp_score), min(r.score, r.opp_score)
        out.append({"week": r.week, "result": f"{a} and {b} tied at {hi:.1f}" if r.outcome == "T" else
                    f"{a if r.outcome == 'W' else b} beat {b if r.outcome == 'W' else a} {hi:.1f} to {lo:.1f}"})
    return out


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
                "team_id": str(t.id),
                "record": t.record,
                "streak": streak(hist),
                "avg_score": round(mean(r.score for r in hist), 1) if hist else None,
                "power_rank": standings.get(t.name, {}).get("power_rank"),
            }
            if (pct := standings.get(t.name, {}).get("playoff_pct")) is not None:
                g[key]["playoff_pct"] = pct
            if side.projected:
                g[key]["projected"] = round(side.projected, 1)
        g["playoff"] = m.is_playoff
        meetings = _earlier_meetings(m, teams, results)
        if meetings:
            g["earlier_meetings"] = meetings
        h, a = g["home"], g["away"]
        g["summary"] = " vs ".join(
            f'{x["team"]} ({x["record"]}' + (f", {_streak_plain(x['streak'])}" if x["streak"] and not _streak_plain(x["streak"]).endswith("(not a streak)") else "") + ")"
            for x in (h, a))
        rows.append(g)
    return rows


def _projected_chance(provider: Provider, week: int, last_week: int, sd: float, historical: bool):
    """The chance side `a` wins a game of `week`, from that week's projections, as the matchup lines price it."""
    projected = {}
    if not historical and week <= last_week and sd > 0:
        projected = {side.team_id: side.projected for m in provider.matchups(week) for _, side in m.labeled_sides if side.projected}

    def chance(g) -> float | None:
        a, b = g.teams
        if g.week != week or a.team not in projected or b.team not in projected:
            return None
        return NormalDist().cdf((projected[a.team] - projected[b.team]) / (sd * math.sqrt(2)))
    return chance


def build_facts(
    provider: Provider,
    report: str,
    week: int | None = None,
    extra_context: str = "",
    reminders: list[str] | None = None,
    dynasty: bool = False,
    league: LeagueConfig | None = None,
    day: date | None = None,
) -> dict:
    if report == "personal":
        if league is None:
            raise LookupError("the personal report needs the league's config (my_team, watchlist)")
        return personal_facts(provider, league, dynasty, week)
    source = league.values if league else "fantasycalc"
    if report == "draft":
        facts = _draft_facts(provider)
    elif report == "wrapped":
        facts = wrapped_facts(provider, losers=bool(league and league.losers_bracket),
                              draft_lottery=bool(dynasty and league and league.draft_lottery))
    elif report == "gameday":
        if day is None:
            raise LookupError("a game-day post needs its day")
        facts = gameday_facts(provider, league, resolve_week(provider, report, week), day)
    elif report == "dynasty":
        facts = dynasty_facts(provider, resolve_week(provider, report, week), source)
    else:
        facts = _week_facts(provider, report, resolve_week(provider, report, week), reminders, source, dynasty,
                            losers=bool(league and league.losers_bracket), draft_lottery=bool(dynasty and league and league.draft_lottery))
        if dynasty and report == "recap" and not facts["league"].get("historical"):
            add_dynasty_watch(provider, facts, source)
    if extra_context:
        facts["commissioner_notes"] = extra_context
    facts["league"]["dynasty"] = bool(dynasty)
    return facts


def _labeled(rows: list[dict], labels: list[dict] | None) -> list[dict]:
    """Bracket games carry their round and seeds."""
    return rows if labels is None else [{**label, **row} for row, label in zip(rows, labels, strict=True)]


def _week_facts(provider: Provider, report: str, week: int, reminders: list[str] | None, source: str = "fantasycalc",
                dynasty: bool | None = None, losers: bool = False, draft_lottery: bool = False) -> dict:
    info = provider.info()
    schedule = provider.schedule()
    through = week if report == "recap" else week - 1
    results = results_by_team(schedule, through)
    historical = through < max(finished_weeks(schedule, info.current_week), default=0)

    reg = info.reg_season_weeks
    raw_teams = provider.teams()
    table = as_of(raw_teams, schedule, min(through, reg), info.median_wins)
    teams = {t.id: t for t in table}
    prev = as_of(raw_teams, schedule, min(through - 1, reg), info.median_wins) if through >= 2 else None
    status = clinch_status(info, table, schedule, min(through, reg)) if through else {}
    txs = provider.transactions(week)
    pending = [] if historical else pending_trades(txs + (provider.transactions(week + 1) if report == "recap" else []))
    strength = None if historical else _roster_strength(provider, info, week + 1 if report == "recap" else week, pending)
    standings = _standings(info, table, prev, status, schedule, through, results, strength)
    by_name = {r["team"]: r for r in standings}

    facts: dict = {
        "report": report,
        "league": league_facts(
            info,
            week=week,
            scoring=info.scoring,
            is_playoffs=week > info.reg_season_weeks,
            weeks_left_in_regular_season=max(info.reg_season_weeks - through, 0),
        ),
        "standings": standings,
    }
    # From the last regular-season recap on, football posts follow the brackets; in a playoff week the week's games are the
    # bracket games alone, never the platform's consolation games.
    brs: list = []
    names = {t.id: t.name for t in raw_teams}
    if info.sport == "nfl" and info.reg_season_weeks <= through and week <= info.last_week:
        final = postseason.final_standings(info, raw_teams, schedule)
        brs = postseason.brackets(provider, info, raw_teams, schedule, losers, through)
        spread = postseason.spread(info, schedule)
        facts.update(postseason.sections(brs, names, {t.id: t.record for t in final}, spread,
                                         _projected_chance(provider, through + 1, info.last_week, spread.sd, historical)))
        if draft_lottery:
            facts["rookie_draft_order"] = postseason.rookie_draft_order(final, info.playoff_teams, (champ := brs[0].end) and champ.team)
    playoff_week = bool(brs) and week > info.reg_season_weeks
    if historical:
        facts["league"]["historical"] = True
        facts["league"]["note"] = (
            f"This is a look-back report written after the fact, as of the end of week {through}. "
            "Only use facts up to that point."
        )
    labels: list[dict] | None = None
    if playoff_week:
        pairs = postseason.week_games(brs, week, provider.lineups(week), names)
        week_games, labels = [m for m, _ in pairs], [label for _, label in pairs]
        if (idle := postseason.resting(brs, week, names)):
            facts["on_bye_this_week"] = idle
    elif not historical and week >= info.current_week:
        week_games = apply_to_matchups(provider.matchups(week), txs)
    else:
        week_games = provider.matchups(week)
    moves = [_describe(t, teams) for t in txs]
    analysis = None
    if info.sport == "nfl" and not historical and txs:
        try:
            analysis = move_analysis(provider, txs, teams, source, dynasty)
        except Exception as e:
            print(f"[moves] analysis unavailable: {type(e).__name__}: {e}")
    if report == "recap":
        played = [m for m in week_games if m.away and m.started]
        facts["games"] = _labeled(game_summaries(week_games, teams), labels)
        facts["awards"] = awards(week_games, teams, results_by_team(schedule, week - 1))
        facts["what_decided_each_game"] = swing_factors(played, teams)
        facts["lineup_blunders"] = lineup_blunders(played, teams)
        if (eff := lineup_efficiency(played, teams)):
            facts["lineup_efficiency_this_week"] = eff
            facts["lineup_efficiency_summary"] = {"worst": eff[0]["team"].strip(), "best": eff[-1]["team"].strip(),
                                                  "perfect_lineups": [r["team"].strip() for r in eff if r["efficiency_pct"] >= 100]}
        if 2 <= through < info.reg_season_weeks:
            facts["schedule_luck"] = schedule_luck(teams, schedule, through, info.reg_season_weeks, strength)
        if (frauds := fraud_alerts(played, teams)):
            facts["fraud_alert"] = frauds
        if info.sport == "nfl" and (needs := last_player_needs(played, teams, info.ppr, limit=1)):
            facts["last_player_needs"] = {"note": "Made-up stat lines: the points a big loser's starter (a different position in each game) would have needed to win, as arithmetic, not real plays.",
                                          "games": needs}
        if info.sport == "nfl" and not historical:
            try:
                rostered = {p.platform_id for players in provider.rosters().values() for p in players}
                heroes = [h for h in free_agent_heroes(played, teams, week, info.season, info.ppr, info.platform, rostered, provider.cache) if h["lost_by"] < CLOSE_LOSS]
            except Exception as e:
                print(f"[free agents] unavailable: {type(e).__name__}: {e}")
                heroes = []
            if heroes:
                facts["free_agent_heroes"] = {"note": "Free agents nobody had heard of (on no roster in this league now) who scored enough that adding "
                                                       "one in place of the named starter would have flipped the loss. Scored standard plus this league's PPR.",
                                              "teams": heroes}
        facts["transactions"] = moves
        if analysis:
            facts["move_analysis"] = analysis
        if 1 <= through <= reg:
            alerts = playoff_alerts(clinch_status(info, prev, schedule, through - 1) if prev else {}, status, names)
            if alerts:
                facts["playoff_alerts"] = alerts
        facts["roster_move_impact"] = move_impact(txs, week_games, teams)
        if brs and week + 1 <= info.last_week:
            nxt = postseason.week_games(brs, week + 1, {}, names)
            facts["next_week_matchups"] = _labeled(_upcoming([m for m, _ in nxt], teams, results, by_name), [x for _, x in nxt])
        else:
            facts["next_week_matchups"] = _upcoming([m for m in schedule if m.week == week + 1], teams, results, by_name)
        if not historical:
            try:
                facts["injured_starters"] = injured_starters(provider.matchups(week + 1), teams)
            except Exception:
                facts["injured_starters"] = injured_starters(week_games, teams)
    else:
        facts["matchups"] = _labeled(_upcoming(week_games, teams, results, by_name), labels)
        sd = postseason.spread(info, schedule).sd
        for g in facts["matchups"]:
            if (o := game_odds(g.get("home") or {}, g.get("away") or {}, sd)):
                g["odds"] = o
        if info.sport == "nfl":
            edges = [e for m in week_games if (e := position_edges(m, teams))]
            if edges:
                facts["position_edges"] = edges
        facts["recent_transactions"] = moves
        if analysis:
            facts["move_analysis"] = analysis
        if not historical:
            facts["injured_starters"] = injured_starters(week_games, teams)
        if (upsets := upset_watch(facts)):
            facts["upset_watch"] = upsets
        if (horses := dark_horses(facts)):
            facts["dark_horses"] = horses

    if reminders and not historical:
        facts["reminders"] = reminders
    # After the injuries: a preview hook counts a favorite's questionable starters.
    facts["story_hooks"] = recap_hooks(facts) if report == "recap" else preview_hooks(facts)
    if not facts["story_hooks"]:
        del facts["story_hooks"]
    return facts


def _draft_facts(provider: Provider) -> dict:
    draft = provider.draft()
    if draft is None or not draft.picks:
        raise LookupError("no completed draft found for this league")
    info = provider.info()
    teams = {t.id: t for t in as_of(provider.teams(), [], 0)}
    return {
        "report": "draft",
        "league": league_facts(info, teams=len(teams)),
        "draft": draft_facts(draft, teams),
    }


