"""Power rankings: blend of all-play record, scoring average and recent form."""

from __future__ import annotations

from collections import defaultdict
from statistics import mean

from ..models import Matchup, Team


def all_play(schedule: list[Matchup], through_week: int) -> dict[str, tuple[int, int]]:
    """Record each team would have if it played every other team every week."""
    by_week: dict[int, list[tuple[str, float]]] = defaultdict(list)
    for m in schedule:
        if m.week <= through_week and m.started:
            for s in m.sides:
                by_week[m.week].append((s.team_id, s.score))
    rec: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for scores in by_week.values():
        for tid, sc in scores:
            for other, osc in scores:
                if other == tid:
                    continue
                rec[tid][0 if sc > osc else 1] += 1 if sc != osc else 0
    return {tid: (w, l) for tid, (w, l) in rec.items()}


def power_rankings(teams: list[Team], schedule: list[Matchup], through_week: int) -> list[dict]:
    ap = all_play(schedule, through_week)
    scores: dict[str, list[float]] = defaultdict(list)
    for m in sorted(schedule, key=lambda m: m.week):
        if m.week <= through_week and m.started:
            for s in m.sides:
                scores[s.team_id].append(s.score)
    if not scores:
        return []
    best_avg = max(mean(v) for v in scores.values()) or 1
    rows = []
    for t in teams:
        w, l = ap.get(t.id, (0, 0))
        ap_pct = w / (w + l) if w + l else 0
        hist = scores.get(t.id, [0])
        avg = mean(hist)
        recent = mean(hist[-3:])
        power = 100 * (0.5 * ap_pct + 0.3 * avg / best_avg + 0.2 * recent / best_avg)
        rows.append(
            {
                "team": t.name,
                "record": t.record,
                "all_play": f"{w}-{l}",
                "avg_score": round(avg, 1),
                "last3_avg": round(recent, 1),
                "power": round(power, 1),
            }
        )
    rows.sort(key=lambda r: r["power"], reverse=True)
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows
