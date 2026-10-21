"""Power rankings: blend of all-play record, scoring average and recent form."""

from __future__ import annotations

from collections import defaultdict
from statistics import mean

from ..models import Matchup, Team
from .weekly import scores_by_team, scores_by_week


def all_play(schedule: list[Matchup], through_week: int) -> dict[str, tuple[int, int]]:
    """Record each team would have if it played every other team every week."""
    rec: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for scores in scores_by_week(schedule, through_week).values():
        for tid, sc in scores.items():
            rec[tid][0] += sum(sc > o for o in scores.values())
            rec[tid][1] += sum(sc < o for o in scores.values())
    return {tid: (w, l) for tid, (w, l) in rec.items()}


def power_rankings(teams: list[Team], schedule: list[Matchup], through_week: int, roster: dict[str, float] | None = None) -> list[dict]:
    """`roster`: each team's current-roster strength as a ratio to the average team (analysis/strength.py)."""
    scores = scores_by_team(schedule, through_week)
    if not scores:
        return []
    ap = all_play(schedule, through_week)
    best_avg = max(mean(v) for v in scores.values()) or 1
    best_roster = max(roster.values()) if roster else 1
    rows = []
    for t in teams:
        w, l = ap.get(t.id, (0, 0))
        ap_pct = w / (w + l) if w + l else 0
        hist = scores.get(t.id, [0])
        avg = mean(hist)
        recent = mean(hist[-3:])
        if roster and t.id in roster:
            power = 100 * (0.35 * ap_pct + 0.2 * avg / best_avg + 0.15 * recent / best_avg + 0.3 * roster[t.id] / best_roster)
        else:
            power = 100 * (0.5 * ap_pct + 0.3 * avg / best_avg + 0.2 * recent / best_avg)
        rows.append(
            {
                "team": t.name,
                "record": t.record,
                "all_play": f"{w}-{l}",
                "avg_score": round(avg, 1),
                "last3_avg": round(recent, 1),
                "power": round(power, 1),
                **({"roster_strength_pct": round(100 * roster[t.id])} if roster and t.id in roster else {}),
            }
        )
    rows.sort(key=lambda r: r["power"], reverse=True)
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows
