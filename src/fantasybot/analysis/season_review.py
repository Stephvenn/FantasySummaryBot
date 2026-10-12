"""End-of-season review ("Wrapped"): the whole season's games, moves and draft, with hindsight.

Pure functions over models, like analysis/weekly.py. A player's points count for a team
only in weeks he was in that team's lineup, so a traded or added player is credited to
whoever actually had him.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from statistics import mean

from ..models import Draft, Matchup, Team, Transaction, team_name
from .power import all_play
from .weekly import Result, best_swap, results_by_team, scores_by_week


@dataclass
class Appearance:
    week: int
    team_id: str
    name: str
    position: str
    points: float
    starter: bool


def appearances(games: list[Matchup]) -> list[Appearance]:
    return [
        Appearance(m.week, side.team_id, p.name, p.position, p.points, p.starter)
        for m in games for side in m.sides for p in side.lineup
    ]


def _started_points(apps: list[Appearance], player: str, team_id: str, from_week: int) -> float:
    return round(sum(a.points for a in apps if a.name == player and a.team_id == team_id and a.week >= from_week and a.starter), 2)


def season_highlights(games: list[Matchup], teams: dict[str, Team]) -> dict:
    played = [m for m in games if m.away and m.started]
    if not played:
        return {}
    name = lambda tid: teams[tid].name  # noqa: E731
    sides = [(m, s) for m in played for s in m.sides]
    hi_m, hi = max(sides, key=lambda x: x[1].score)
    lo_m, lo = min(sides, key=lambda x: x[1].score)
    blow = max(played, key=lambda m: m.margin)
    close = min(played, key=lambda m: m.margin)
    game = lambda m: f"{name(m.winner_side().team_id)} over {name(m.loser_side().team_id)} by {m.margin:.2f} (week {m.week})" if m.winner_side() else f"tie (week {m.week})"  # noqa: E731
    return {
        "highest_score": f"{name(hi.team_id)} {hi.score:.2f} (week {hi_m.week})",
        "lowest_score": f"{name(lo.team_id)} {lo.score:.2f} (week {lo_m.week})",
        "biggest_blowout": game(blow),
        "closest_game": game(close),
    }


def player_awards(apps: list[Appearance], teams: dict[str, Team]) -> dict:
    """MVP (most points started for one team), and the most one-man team."""
    started = [a for a in apps if a.starter]
    if not started:
        return {}
    by_player: dict[tuple[str, str], float] = defaultdict(float)
    by_team: dict[str, float] = defaultdict(float)
    for a in started:
        by_player[(a.name, a.team_id)] += a.points
        by_team[a.team_id] += a.points
    (mvp, mvp_team), mvp_pts = max(by_player.items(), key=lambda x: x[1])
    share = {k: v / by_team[k[1]] for k, v in by_player.items() if by_team[k[1]]}
    (carry, carry_team), carry_share = max(share.items(), key=lambda x: x[1])
    best_week = max(started, key=lambda a: a.points)
    return {
        "mvp": f"{mvp} for {team_name(teams, mvp_team)}: {mvp_pts:.1f} points started",
        "one_man_team": f"{team_name(teams, carry_team)}: {carry} scored {carry_share:.0%} of their started points",
        "best_single_game": f"{best_week.name} {best_week.points:.1f} for {team_name(teams, best_week.team_id)} (week {best_week.week})",
    }


def lineup_management(games: list[Matchup], teams: dict[str, Team]) -> list[dict]:
    """Points each team left on the bench (best single swap per week) and games that cost them."""
    left: dict[str, float] = defaultdict(float)
    lost: dict[str, int] = defaultdict(int)
    for m in games:
        if not m.started:
            continue
        loser = m.loser_side()
        for side in m.sides:
            swap = best_swap(side)
            if swap:
                left[side.team_id] += swap[2]
                if side is loser and swap[2] > m.margin:
                    lost[side.team_id] += 1
    rows = [{"team": teams[t].name, "bench_points_left": round(left[t], 1), "games_lost_to_lineup": lost[t]} for t in teams]
    return sorted(rows, key=lambda r: r["bench_points_left"])


def luck(teams: dict[str, Team], schedule: list[Matchup], through_week: int) -> list[dict]:
    """Actual wins versus the wins an average schedule would give (all-play win rate x games)."""
    ap = all_play(schedule, through_week)
    results = results_by_team(schedule, through_week)
    rows = []
    for tid, t in teams.items():
        w, l = ap.get(tid, (0, 0))
        games = len(results.get(tid, []))
        expected = games * w / (w + l) if w + l else 0
        actual = sum(r.outcome == "W" for r in results.get(tid, [])) + 0.5 * sum(r.outcome == "T" for r in results.get(tid, []))
        rows.append({"team": t.name, "wins": actual, "expected_wins": round(expected, 1), "luck": round(actual - expected, 1), "all_play": f"{w}-{l}"})
    return sorted(rows, key=lambda r: -r["luck"])


def schedule_swaps(teams: dict[str, Team], schedule: list[Matchup], through_week: int) -> list[dict]:
    """Each team's record with every other team's schedule: the best and worst it could have been."""
    weekly = scores_by_week(schedule, through_week)
    opponent = {(m.week, s.team_id): o.team_id for m in schedule if m.away and m.week <= through_week for s, o in ((m.home, m.away), (m.away, m.home))}
    rows = []
    for me in teams:
        records = {}
        for other in teams:
            w = l = 0
            for week, scores in weekly.items():
                opp = opponent.get((week, other))
                if opp is None or me not in scores:
                    continue
                opp = other if opp == me else opp  # facing yourself means facing that schedule's owner
                if scores[me] > scores.get(opp, 0):
                    w += 1
                elif scores[me] < scores.get(opp, 0):
                    l += 1
            records[other] = (w, l)
        best = max(records, key=lambda o: records[o][0])
        worst = min(records, key=lambda o: records[o][0])
        rows.append({
            "team": teams[me].name,
            "actual": "{}-{}".format(*records[me]),
            "best": f"{records[best][0]}-{records[best][1]} with {teams[best].name}'s schedule",
            "worst": f"{records[worst][0]}-{records[worst][1]} with {teams[worst].name}'s schedule",
        })
    return rows


def rivalries(results: dict[str, list[Result]], teams: dict[str, Team]) -> dict:
    """Each team's nemesis (the opponent that beat them most), and season series."""
    series: dict[tuple[str, str], list[Result]] = defaultdict(list)
    for tid, rs in results.items():
        for r in rs:
            series[(tid, r.opp_id)].append(r)
    nemesis = {}
    for tid in teams:
        losses = [(opp, [r for r in rs if r.outcome == "L"]) for (me, opp), rs in series.items() if me == tid]
        losses = [(opp, ls) for opp, ls in losses if ls]
        if losses:
            opp, ls = max(losses, key=lambda x: (len(x[1]), sum(r.opp_score - r.score for r in x[1])))
            nemesis[teams[tid].name] = f"{team_name(teams, opp)} ({len(ls)} loss{'es' if len(ls) > 1 else ''})"
    repeat = [
        f"{teams[a].name} vs {team_name(teams, b)}: {sum(r.outcome == 'W' for r in rs)}-{sum(r.outcome == 'L' for r in rs)}"
        for (a, b), rs in series.items() if len(rs) > 1 and a < b and a in teams
    ]
    return {"nemesis": nemesis, "season_series": repeat}


def trade_review(txs: list[tuple[int, Transaction]], apps: list[Appearance], teams: dict[str, Team]) -> list[dict]:
    """Every trade with hindsight: points each side got from what it received (started for them afterwards)."""
    out = []
    for week, tx in txs:
        if tx.kind != "trade":
            continue
        sides = []
        for tid in tx.team_ids:
            got = [p for p, t in tx.adds if t == tid]
            picks = [p for p, t in tx.picks if t == tid]
            pts = sum(_started_points(apps, p, tid, week) for p in got)
            sides.append({"team": team_name(teams, tid), "received": got + picks, "points_started_since": round(pts, 1)})
        if len(sides) >= 2:
            best = max(sides, key=lambda s: s["points_started_since"])
            margin = best["points_started_since"] - min(s["points_started_since"] for s in sides)
            row = {"week": week, "sides": sides, "won_by": best["team"] if margin >= 10 else "too close to call", "margin": round(margin, 1)}
            if tx.picks:
                row["note"] = "draft picks and future value aren't counted"
            out.append(row)
    return out


def waiver_review(txs: list[tuple[int, Transaction]], apps: list[Appearance], teams: dict[str, Team], top: int = 5) -> dict:
    adds, drops = [], []
    for week, tx in txs:
        if tx.kind == "trade":
            continue
        for p, tid in tx.adds:
            pts = _started_points(apps, p, tid, week)
            adds.append({"team": team_name(teams, tid), "player": p, "week": week, "points_started": pts, "faab": tx.bid,
                         "points_per_faab_dollar": round(pts / tx.bid, 1) if tx.bid else None})
        for p, tid in tx.drops:
            elsewhere = round(sum(a.points for a in apps if a.name == p and a.team_id != tid and a.week >= week and a.starter), 1)
            if elsewhere:
                drops.append({"team": team_name(teams, tid), "dropped": p, "week": week, "points_for_other_teams": elsewhere})
    spent: dict[str, int] = defaultdict(int)
    for a in adds:
        spent[a["team"]] += a["faab"] or 0
    return {
        "best_adds": sorted(adds, key=lambda a: -a["points_started"])[:top],
        "worst_faab_buys": sorted((a for a in adds if a["faab"]), key=lambda a: (a["points_started"] / a["faab"], -a["faab"]))[:3],
        "drops_that_hurt": sorted(drops, key=lambda d: -d["points_for_other_teams"])[:top],
        "moves_by_team": dict(sorted(((t.name, sum(a["team"] == t.name for a in adds)) for t in teams.values()), key=lambda x: -x[1])),
        "faab_spent_by_team": dict(sorted(spent.items(), key=lambda x: -x[1])) if spent else {},
    }


def draft_review(draft: Draft | None, apps: list[Appearance], teams: dict[str, Team], top: int = 3) -> dict:
    """Steals and busts in hindsight: season points (any team's lineup) against draft position."""
    if not draft or not draft.picks:
        return {}
    total: dict[str, float] = defaultdict(float)
    for a in apps:
        if a.starter:
            total[a.name] += a.points
    picks = [(p, total.get(p.player, 0.0)) for p in draft.picks]
    rank = {p.player: i for i, (p, _) in enumerate(sorted(picks, key=lambda x: -x[1]), 1)}
    fmt = lambda p, pts: f"{p.player} (R{p.round}.{p.pick:02d} by {team_name(teams, p.team_id)}): {pts:.1f} pts, #{rank[p.player]} of all picks"  # noqa: E731
    steals = sorted(picks, key=lambda x: rank[x[0].player] - x[0].overall)[:top]
    busts = sorted((x for x in picks if x[0].round <= 3), key=lambda x: x[0].overall - rank[x[0].player])[:top]
    by_team = defaultdict(float)
    for p, pts in picks:
        by_team[p.team_id] += pts
    best_draft = max(by_team, key=by_team.get)
    return {
        "steals": [fmt(p, pts) for p, pts in steals],
        "busts": [fmt(p, pts) for p, pts in busts],
        "best_draft_class": f"{team_name(teams, best_draft)}: {by_team[best_draft]:.0f} started points from its draft picks",
    }


def team_cards(teams: dict[str, Team], final_rank: dict[str, int], games: list[Matchup], apps: list[Appearance],
               results: dict[str, list[Result]], champion: str | None) -> list[dict]:
    cards = []
    for tid, t in teams.items():
        mine = [s for m in games if m.started for s in m.sides if s.team_id == tid]
        weeks = {m.week: s.score for m in games if m.started for s in m.sides if s.team_id == tid}
        top: dict[str, float] = defaultdict(float)
        for a in apps:
            if a.team_id == tid and a.starter:
                top[a.name] += a.points
        streak = best = 0
        for r in results.get(tid, []):
            streak = streak + 1 if r.outcome == "W" else 0
            best = max(best, streak)
        cards.append({
            "team": t.name,
            "owner": t.owner,
            "champion": tid == champion,
            "regular_season_finish": final_rank.get(tid),
            "record": t.record,
            "points_for": round(t.points_for, 1),
            "points_against": round(t.points_against, 1),
            "avg_score": round(mean(s.score for s in mine), 1) if mine else None,
            "best_week": f"week {max(weeks, key=weeks.get)}: {max(weeks.values()):.1f}" if weeks else None,
            "worst_week": f"week {min(weeks, key=weeks.get)}: {min(weeks.values()):.1f}" if weeks else None,
            "top_players": [f"{n} {p:.1f}" for n, p in sorted(top.items(), key=lambda x: -x[1])[:3]],
            "longest_win_streak": best,
        })
    return sorted(cards, key=lambda c: (not c["champion"], c["regular_season_finish"] or 99))
