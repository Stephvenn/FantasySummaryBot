"""Extra talking points for the league posts: lineup efficiency, records, matchup edges.

Nothing here quotes player values; it's all points, scores and results."""

from __future__ import annotations

from collections import defaultdict
from statistics import mean

from ..models import Matchup, Side, Team
from .positions import ALIASES, CORE_POSITIONS, SLOT_ELIGIBLE, can_fill
from .season_review import luck
from .weekly import results_by_team, scores_by_team



def optimal_points(side: Side) -> float | None:
    """The most this lineup could have scored with the same players and slots, or None if the
    slots aren't known (basketball, or a platform that doesn't say which slot each starter filled)."""
    slots = [ALIASES.get(p.slot, p.slot) for p in side.lineup if p.starter]
    if not slots or any(s not in SLOT_ELIGIBLE for s in slots):
        return None
    pool = sorted((p for p in side.lineup if p.position), key=lambda p: -p.points)
    total = 0.0
    for slot in sorted(slots, key=lambda s: len(SLOT_ELIGIBLE[s])):  # tightest slots first
        pick = next((p for p in pool if can_fill(slot, p.position)), None)
        if pick:
            pool.remove(pick)
            total += pick.points
    return max(total, sum(p.points for p in side.lineup if p.starter))  # never less than what the starters actually scored


def lineup_efficiency(games: list[Matchup], teams: dict[str, Team]) -> list[dict]:
    """This week, per team: points scored by starters, best possible, and how much was left on the bench."""
    rows = []
    for m in games:
        for side in m.sides:
            best = optimal_points(side)
            if best is None or best <= 0:
                continue
            actual = sum(p.points for p in side.lineup if p.starter)
            rows.append({"team": teams[side.team_id].name, "scored": round(actual, 1), "best_possible": round(best, 1),
                         "points_left": round(max(best - actual, 0), 1), "efficiency_pct": int(100 * min(actual / best, 1))})
    return sorted(rows, key=lambda r: (r["efficiency_pct"], -r["points_left"]))


def season_efficiency(prior_weeks: list[list[dict]], this_week: list[dict]) -> list[dict]:
    """Add this week to the earlier recaps' weekly numbers: a season-long leaderboard, best first."""
    tot: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0, 0])
    for week in [*prior_weeks, this_week]:
        for r in week:
            t = tot[r["team"]]
            t[0] += r["scored"]
            t[1] += r["best_possible"]
            t[2] += 1
    rows = [{"team": k, "efficiency_pct": round(100 * s / b) if b else None, "points_left": round(b - s, 1), "weeks": n}
            for k, (s, b, n) in tot.items()]
    return sorted(rows, key=lambda r: -(r["efficiency_pct"] or 0))


RECORDS = {
    "high_score": ("highest team score", max, lambda a: a.get("score"), lambda a: a.get("team")),
    "low_score": ("lowest team score", min, lambda a: a.get("score"), lambda a: a.get("team")),
    "biggest_blowout": ("biggest blowout", max, lambda a: a.get("margin"), lambda a: a.get("winner")),
    "closest_game": ("closest game", min, lambda a: a.get("margin"), lambda a: a.get("winner")),
}


def league_records(recaps: list[dict]) -> dict:
    """The league's records from saved recaps (each has season, week and facts), as far back as history goes."""
    best: dict = {}
    for r in recaps:
        awards = (r.get("facts") or {}).get("awards") or {}
        for key, (_, pick, val, who) in RECORDS.items():
            a = awards.get(key)
            if not a or val(a) is None:
                continue
            cur = best.get(key)
            if cur is None or pick(val(a), cur["value"]) == val(a) and val(a) != cur["value"]:
                best[key] = {"value": val(a), "who": who(a), "season": r.get("season"), "week": r.get("week")}
    return best


def records_watch(prior_recaps: list[dict], awards: dict) -> dict:
    """Which of the league records this week's games broke or tied, and the standing records."""
    prior = league_records(prior_recaps)
    broken = []
    for key, (label, pick, val, who) in RECORDS.items():
        a, cur = awards.get(key), prior.get(key)
        if not a or val(a) is None or cur is None:
            continue
        if val(a) != cur["value"] and pick(val(a), cur["value"]) == val(a):
            broken.append({"record": label, "new": val(a), "by": who(a), "old": cur["value"], "old_holder": cur["who"],
                           "set_in": f"{cur['season']} week {cur['week']}"})
    return {"broken_this_week": broken, "standing_records": prior,
            "note": "Records only go back to when this bot started saving recaps."}


def position_edges(m: Matchup, teams: dict[str, Team]) -> dict | None:
    """Where each lineup is projected to beat the other, by position (football, when projections exist)."""
    if not m.away:
        return None
    sums = {}
    for side in m.sides:
        starters = [p for p in side.lineup if p.starter and p.projected is not None]
        if len(starters) < max(4, sum(p.starter for p in side.lineup) // 2):
            return None
        sums[side.team_id] = {pos: sum(p.projected for p in starters if p.position == pos) for pos in CORE_POSITIONS}
    a, b = m.home.team_id, m.away.team_id
    edges = [(pos, sums[a][pos] - sums[b][pos]) for pos in CORE_POSITIONS if sums[a][pos] or sums[b][pos]]
    edges = [e for e in edges if abs(e[1]) >= 1.0]
    if not edges:
        return None
    edges.sort(key=lambda e: -abs(e[1]))
    return {"home": teams[a].name, "away": teams[b].name,
            "edges": [f"{pos}: {teams[a if d > 0 else b].name} by {abs(d):.1f} projected" for pos, d in edges[:3]]}


MAX_BELOW = 2  # a fraud beat at most this many teams' scores: its opponent and one other


def fraud_alerts(games: list[Matchup], teams: dict[str, Team]) -> list[dict]:
    """Winners whose score was among the three lowest of the week: they would have lost to nearly every other team, and won only
    because of who they drew. (Strictly, "would have lost to everyone" means being second lowest; this allows one more.)"""
    done = [m for m in games if m.away and m.started]
    scores = [s.score for m in done for s in m.sides]
    if len(scores) < 6:
        return []
    out = []
    for m in done:
        win, lose = m.winner_side(), m.loser_side()
        if not win or not lose:
            continue
        below = sum(sc < win.score for sc in scores)  # teams that scored less, including the opponent
        if below <= MAX_BELOW:
            out.append({"team": teams[win.team_id].name.strip(), "score": round(win.score, 2), "beat": teams[lose.team_id].name.strip(),
                        "beat_score": round(lose.score, 2), "teams_that_outscored_them": len(scores) - 1 - below,
                        "teams_in_league": len(scores),
                        "note": f"Their score was the {'lowest' if below == 0 else 'second-lowest' if below == 1 else 'third-lowest'} of the whole week, yet they won: "
                                f"{len(scores) - 1 - below} of the other {len(scores) - 1} teams scored more than {win.score:.1f}."})
    return sorted(out, key=lambda x: x["score"])[:2]


def schedule_luck(teams: dict[str, Team], schedule: list[Matchup], through: int, reg_weeks: int, strength: dict | None = None) -> dict:
    """Every team's luck from its schedule (actual wins vs the wins an average schedule would give) and strength of schedule (1 = toughest).
    Opponents already faced are judged by how they scored. Opponents still to face are judged by their current rosters when `strength`
    (the roster outlook) is given: each opponent's expected score that week vs the league's average team, so injuries, byes and trades count."""
    ratio = (strength or {}).get("ratio") or {}
    avg = {tid: mean(v) for tid, v in scores_by_team(schedule, through).items()}
    results = results_by_team(schedule, through)
    ahead: dict[str, list[str]] = defaultdict(list)
    ahead_roster: dict[str, list[float]] = defaultdict(list)
    for m in schedule:
        if m.away and through < m.week <= reg_weeks and not m.is_playoff:
            ahead[m.home.team_id].append(m.away.team_id)
            ahead[m.away.team_id].append(m.home.team_id)
            for me, opp in ((m.home.team_id, m.away.team_id), (m.away.team_id, m.home.team_id)):
                if (r := ratio.get(opp, {}).get(m.week)) is not None:
                    ahead_roster[me].append(r)
    by_name = {t.name: tid for tid, t in teams.items()}
    rows = []
    for r in luck(teams, schedule, through):
        tid = by_name[r["team"]]
        rs = results.get(tid, [])
        faced = [avg[x.opp_id] for x in rs if x.opp_id in avg]
        coming = [avg[o] for o in ahead.get(tid, []) if o in avg]
        rows.append({**r, "team": r["team"].strip(), "record": f"{sum(x.outcome == 'W' for x in rs)}-{sum(x.outcome == 'L' for x in rs)}",
                     "faced_avg": round(mean(faced), 1) if faced else None, "ahead_avg": round(mean(coming), 1) if coming else None})
        # Only when every game still to play has a roster reading, so no team is judged on a different footing from the rest
        if len(ahead_roster.get(tid, [])) == len(ahead.get(tid, [])) and ahead_roster.get(tid):
            rows[-1]["ahead_strength_pct"] = round(100 * mean(ahead_roster[tid]))
    use_roster = bool(rows) and all("ahead_strength_pct" in r for r in rows if r["ahead_avg"] is not None) and any("ahead_strength_pct" in r for r in rows)
    for key, rank in (("faced_avg", "faced_rank"), ("ahead_strength_pct" if use_roster else "ahead_avg", "ahead_rank")):
        have = sorted((r for r in rows if r[key] is not None), key=lambda r: -r[key])
        for i, r in enumerate(have, 1):
            r[rank] = i
    return {"note": "luck = actual wins minus the wins an average schedule would give (positive = lucky). faced_avg / ahead_avg = the average "
                    "score of the opponents already faced / still to face; rank 1 = toughest schedule." + (
                " The rank for games still to play uses the opponents' current rosters instead (ahead_strength_pct: 100 = an average team, "
                "counting injuries, byes and trades), so ahead_avg may disagree with ahead_rank." if use_roster else ""),
            "ahead_basis": "current rosters" if use_roster else "scoring average",
            "toughest_faced": next((r["team"] for r in rows if r.get("faced_rank") == 1), None),
            "easiest_faced": max(rows, key=lambda r: r.get("faced_rank") or 0)["team"] if rows else None,
            "toughest_ahead": next((r["team"] for r in rows if r.get("ahead_rank") == 1), None),
            "easiest_ahead": max(rows, key=lambda r: r.get("ahead_rank") or 0)["team"] if rows else None,
            "luckiest": rows[0]["team"] if rows else None, "unluckiest": rows[-1]["team"] if rows else None, "teams": rows}
