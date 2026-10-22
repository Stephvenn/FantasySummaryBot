"""Obscure free agents who would have won a team its game.

For every team that lost, look for players nobody has heard of (undrafted or late picks with next to no points before
that week) who are on no roster in the league and scored enough in that week to have flipped the result by replacing
a starter. Football only: it uses nflverse weekly points, scored standard plus the league's points per reception."""

from __future__ import annotations

from ..model.data import week1_rosters, weekly_stats
from ..model.features import points
from ..models import Matchup, Team
from ..net import DiskCache
from .positions import can_fill

SKILL = ("QB", "RB", "WR", "TE")
UNHEARD_OF_POINTS = 40.0  # fewer fantasy points than this before the week
LATE_PICK = 100  # drafted at or after this pick, or not drafted at all


def free_agent_heroes(games: list[Matchup], teams: dict[str, Team], week: int, season: int, ppr: float, platform: str,
                      rostered: set[str], cache: DiskCache, limit: int = 4) -> list[dict]:
    """The best obscure free agents of `week`, at most one per losing team, closest losses first."""
    stats = [r for r in weekly_stats(season, cache) if r["week"] <= week]
    rosters = week1_rosters(season, cache)
    id_field = "espn_id" if platform == "espn" else "sleeper_id"
    before: dict[str, float] = {}
    this_week = []
    for r in stats:
        if r["week"] < week:
            before[r["id"]] = before.get(r["id"], 0.0) + points(r, ppr)
        elif r["pos"] in SKILL:
            this_week.append(r)
    pool = []
    for r in this_week:
        info = rosters.get(r["id"]) or {}
        pid = info.get(id_field)
        if not pid or str(pid) in rostered:
            continue  # on someone's roster (or we can't tell): not a free agent
        pick = info.get("draft_pick")
        if before.get(r["id"], 0.0) >= UNHEARD_OF_POINTS or (pick and pick < LATE_PICK):
            continue  # somebody people had heard of
        pool.append({"name": info.get("name", r["id"]), "pos": r["pos"], "nfl_team": r["team"], "points": points(r, ppr),
                     "obscurity": before.get(r["id"], 0.0)})
    out, used = [], set()
    for m in sorted(games, key=lambda g: g.margin):  # closest losses pick first, and nobody is handed the same player twice
        loser, winner = m.loser_side(), m.winner_side()
        if not (m.away and m.started and loser and winner):
            continue
        starters = [p for p in loser.lineup if p.starter and p.slot]
        best = None
        for fa in pool:
            if fa["name"] in used:
                continue
            replaceable = [p for p in starters if can_fill(p.slot, fa["pos"])]
            if not replaceable:
                continue
            weakest = min(replaceable, key=lambda p: p.points)
            gain = fa["points"] - weakest.points
            if gain > m.margin and (best is None or fa["obscurity"] < best[0]["obscurity"] or (fa["obscurity"] == best[0]["obscurity"] and gain > best[2])):
                best = (fa, weakest, gain)
        if best:
            fa, weakest, gain = best
            used.add(fa["name"])
            out.append({"team": teams[loser.team_id].name.strip(), "lost_by": round(m.margin, 2), "free_agent": fa["name"], "position": fa["pos"],
                        "nfl_team": fa["nfl_team"], "points": round(fa["points"], 1), "replaces": f"{weakest.name} ({weakest.points:.1f})",
                        "would_have_won_by": round(gain - m.margin, 1),
                        "points_before_this_week": round(fa["obscurity"], 1)})
    return out[:limit]
