"""Extra talking points for the league posts: lineup efficiency, records, matchup edges.

Nothing here quotes player values; it's all points, scores and results."""

from __future__ import annotations

from collections import defaultdict

from ..models import Matchup, Side, Team
from .positions import ALIASES, SLOT_ELIGIBLE, can_fill

CORE = ("QB", "RB", "WR", "TE")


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
                         "points_left": round(max(best - actual, 0), 1), "efficiency_pct": round(100 * min(actual / best, 1))})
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
        sums[side.team_id] = {pos: sum(p.projected for p in starters if p.position == pos) for pos in CORE}
    a, b = m.home.team_id, m.away.team_id
    edges = [(pos, sums[a][pos] - sums[b][pos]) for pos in CORE if sums[a][pos] or sums[b][pos]]
    edges = [e for e in edges if abs(e[1]) >= 1.0]
    if not edges:
        return None
    edges.sort(key=lambda e: -abs(e[1]))
    return {"home": teams[a].name, "away": teams[b].name,
            "edges": [f"{pos}: {teams[a if d > 0 else b].name} by {abs(d):.1f} projected" for pos, d in edges[:3]]}
