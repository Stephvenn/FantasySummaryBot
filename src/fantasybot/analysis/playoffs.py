"""Monte Carlo playoff odds.

Each remaining regular-season game is simulated by drawing both teams' scores
from a normal distribution fit to their season so far. Seeds are decided by
wins, then points for (divisions are ignored).
"""

from __future__ import annotations

import random
from collections import defaultdict
from statistics import mean, pstdev

from ..models import LeagueInfo, Matchup, Team


def playoff_odds(
    info: LeagueInfo,
    teams: list[Team],
    schedule: list[Matchup],
    through_week: int,
    sims: int = 10_000,
    seed: int | None = 42,
) -> list[dict]:
    rng = random.Random(seed)
    history: dict[str, list[float]] = defaultdict(list)
    for m in schedule:
        if m.week <= through_week and m.started:
            for s in m.sides:
                history[s.team_id].append(s.score)

    all_scores = [x for v in history.values() for x in v] or [100.0]
    league_sd = pstdev(all_scores) or 1.0
    league_avg = mean(all_scores)
    dist = {}
    for t in teams:
        h = history.get(t.id, [])
        # Shrink toward league average early in the season.
        weight = min(len(h), 6) / 6
        mu = weight * (mean(h) if h else league_avg) + (1 - weight) * league_avg
        sd = pstdev(h) if len(h) >= 3 else league_sd
        dist[t.id] = (mu, max(sd, league_sd * 0.5))

    remaining = [
        (m.home.team_id, m.away.team_id)
        for m in schedule
        if m.away and through_week < m.week <= info.reg_season_weeks and not m.is_playoff
    ]
    base = {t.id: (t.wins + 0.5 * t.ties, t.points_for) for t in teams}
    made = defaultdict(int)
    top_seed = defaultdict(int)
    n_teams = min(info.playoff_teams, len(teams))

    for _ in range(sims):
        wins = {tid: w for tid, (w, _) in base.items()}
        pf = {tid: p for tid, (_, p) in base.items()}
        for a, b in remaining:
            if info.scoring == "categories":
                # No score distribution for category leagues: use win rate.
                pa = (base[a][0] + 1) / (base[a][0] + base[b][0] + 2)
                wins[a if rng.random() < pa else b] += 1
                continue
            sa = rng.gauss(*dist[a])
            sb = rng.gauss(*dist[b])
            pf[a] += sa
            pf[b] += sb
            wins[a if sa > sb else b] += 1
        order = sorted(wins, key=lambda tid: (wins[tid], pf[tid]), reverse=True)
        for tid in order[:n_teams]:
            made[tid] += 1
        top_seed[order[0]] += 1

    rows = [
        {
            "team": t.name,
            "record": t.record,
            "playoff_pct": round(100 * made[t.id] / sims, 1),
            "top_seed_pct": round(100 * top_seed[t.id] / sims, 1),
        }
        for t in teams
    ]
    rows.sort(key=lambda r: (r["playoff_pct"], r["top_seed_pct"]), reverse=True)
    return rows
