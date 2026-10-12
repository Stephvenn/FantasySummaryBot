"""Monte Carlo playoff odds.

Each simulated season first draws every team's "true" scoring level (their
average so far, pulled toward the league average and blurred by how few games
we've seen), then plays out the remaining regular-season games with weekly
noise. Seeds are decided by wins, then points for (divisions are ignored).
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
        n = len(h)
        # Regress toward the league average: after 4 games a team's average counts half.
        weight = n / (n + 4)
        mu = weight * (mean(h) if h else league_avg) + (1 - weight) * league_avg
        # Weekly noise: mostly the league-wide spread (team spreads are unreliable on few games).
        sd = (pstdev(h) * n + league_sd * 4) / (n + 4) if n else league_sd
        # Uncertainty in the team's true level shrinks as games accumulate.
        level_sd = league_sd / ((n + 4) ** 0.5)
        dist[t.id] = (mu, sd, level_sd)

    base = {t.id: (t.wins + 0.5 * t.ties, t.points_for) for t in teams}
    made = defaultdict(int)
    top_seed = defaultdict(int)
    n_teams = min(info.playoff_teams, len(teams))

    by_week: dict[int, list[tuple[str, str]]] = defaultdict(list)
    for m in schedule:
        if m.away and through_week < m.week <= info.reg_season_weeks and not m.is_playoff:
            by_week[m.week].append((m.home.team_id, m.away.team_id))

    for _ in range(sims):
        wins = {tid: w for tid, (w, _) in base.items()}
        pf = {tid: p for tid, (_, p) in base.items()}
        level = {tid: rng.gauss(mu, lsd) for tid, (mu, _, lsd) in dist.items()}
        for games in by_week.values():
            week_scores = {}
            for a, b in games:
                if info.scoring == "categories":
                    # No score distribution for category leagues: use win rate.
                    pa = (base[a][0] + 1) / (base[a][0] + base[b][0] + 2)
                    wins[a if rng.random() < pa else b] += 1
                    continue
                sa = rng.gauss(level[a], dist[a][1])
                sb = rng.gauss(level[b], dist[b][1])
                pf[a] += sa
                pf[b] += sb
                wins[a if sa > sb else b] += 1
                week_scores[a], week_scores[b] = sa, sb
            if info.median_wins and week_scores:
                ranked = sorted(week_scores, key=week_scores.get, reverse=True)
                for tid in ranked[: len(ranked) // 2]:
                    wins[tid] += 1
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
