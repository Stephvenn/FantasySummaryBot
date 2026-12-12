"""Monte Carlo playoff odds."""

from __future__ import annotations

from collections import defaultdict
from statistics import mean, pstdev

import numpy as np

from ..models import LeagueInfo, Matchup, Team
from .sim import incidence
from .weekly import scores_by_team


ROSTER_WEIGHT = 0.25
ROSTER_MISS = 0.06


def playoff_odds(
    info: LeagueInfo,
    teams: list[Team],
    schedule: list[Matchup],
    through_week: int,
    sims: int = 10_000,
    seed: int | None = 42,
    strength: dict[str, float] | None = None,
    roster: dict[str, dict[int, float]] | None = None,
    roster_weight: float = ROSTER_WEIGHT,
) -> list[dict]:
    """`strength` scales a team's expected score in remaining games (e.g. 1.05 = 5% better after a trade)."""
    history = scores_by_team(schedule, through_week)

    all_scores = [x for v in history.values() for x in v] or [100.0]
    league_sd = pstdev(all_scores) or 1.0
    league_avg = mean(all_scores)
    dist = {}
    for t in teams:
        h = history.get(t.id, [])
        n = len(h)
        weight = n / (n + 4)
        mu = (weight * (mean(h) if h else league_avg) + (1 - weight) * league_avg) * (strength or {}).get(t.id, 1.0)
        sd = (pstdev(h) * n + league_sd * 4) / (n + 4) if n else league_sd
        level_sd = league_sd / ((n + 4) ** 0.5)
        dist[t.id] = (mu, sd, level_sd)

    blend = roster_weight if roster and all(t.id in roster for t in teams) else 0.0
    at = {t.id: i for i, t in enumerate(teams)}
    count = len(teams)
    start_wins = [t.wins + 0.5 * t.ties for t in teams]
    start_pf = [t.points_for for t in teams]
    by_week: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for m in schedule:
        if m.away and through_week < m.week <= info.reg_season_weeks and not m.is_playoff:
            by_week[m.week].append((at[m.home.team_id], at[m.away.team_id]))
    weeks = list(by_week.items())
    n_teams = min(info.playoff_teams, len(teams))
    rng = np.random.default_rng(seed)
    wins = np.tile(np.array(start_wins, float), (sims, 1))
    pf = np.tile(np.array(start_pf, float), (sims, 1))
    points = info.scoring != "categories"
    if points:
        level = np.array([dist[t.id][0] for t in teams]) + rng.standard_normal((sims, count)) * np.array([dist[t.id][2] for t in teams])
        sds = np.array([dist[t.id][1] for t in teams])
        if blend:
            miss = rng.standard_normal((sims, count)) * (ROSTER_MISS * league_avg)
    for week, games in weeks:
        home, away = [g[0] for g in games], [g[1] for g in games]
        if points:
            centre = (1 - blend) * level + blend * (league_avg * np.array([roster[t.id].get(week, 1.0) for t in teams]) + miss) if blend else level
            sa = centre[:, home] + rng.standard_normal((sims, len(games))) * sds[home]
            sb = centre[:, away] + rng.standard_normal((sims, len(games))) * sds[away]
            won = sa > sb
        else:
            w = np.array(start_wins)
            won = rng.random((sims, len(games))) < (w[home] + 1) / (w[home] + w[away] + 2)
        h, a = incidence(home, count), incidence(away, count)
        wins += won @ h + ~won @ a
        if points:
            pf += sa @ h + sb @ a
            half = len(games)
            if info.median_wins and half:
                cols = np.array(home + away)
                top = np.argpartition(-np.hstack((sa, sb)), half - 1, axis=1)[:, :half]
                wins[np.arange(sims)[:, None], cols[top]] += 1
    order = np.lexsort((-pf, -wins))
    made = np.bincount(order[:, :n_teams].ravel(), minlength=count)
    top_seed = np.bincount(order[:, 0], minlength=count)

    rows = [
        {
            "team": t.name,
            "record": t.record,
            "playoff_pct": round(100 * float(made[i]) / sims, 1),
            "top_seed_pct": round(100 * float(top_seed[i]) / sims, 1),
        }
        for i, t in enumerate(teams)
    ]
    rows.sort(key=lambda r: (r["playoff_pct"], r["top_seed_pct"]), reverse=True)
    return rows


def clinch_status(info: LeagueInfo, teams: list[Team], schedule: list[Matchup], through_week: int) -> dict[str, str]:
    """Mathematical (not simulated) playoff status by team id: "clinched_top_seed", "clinched", "eliminated" or ""."""
    remaining = defaultdict(int)
    for m in schedule:
        if m.away and through_week < m.week <= info.reg_season_weeks and not m.is_playoff:
            remaining[m.home.team_id] += 1
            remaining[m.away.team_id] += 1
    weeks_left = max(info.reg_season_weeks - through_week, 0)
    spots = min(info.playoff_teams, len(teams))
    if not weeks_left:
        order = sorted(teams, key=lambda t: (t.wins + 0.5 * t.ties, t.points_for), reverse=True)
        return {t.id: "clinched_top_seed" if i == 0 else "clinched" if i < spots else "eliminated" for i, t in enumerate(order)}
    now = {t.id: t.wins + 0.5 * t.ties for t in teams}
    best = {t.id: now[t.id] + remaining[t.id] + (weeks_left if info.median_wins else 0) for t in teams}
    out = {}
    for t in teams:
        could_catch = sum(best[o.id] >= now[t.id] for o in teams if o.id != t.id)
        surely_ahead = sum(now[o.id] > best[t.id] for o in teams if o.id != t.id)
        out[t.id] = (
            "clinched_top_seed" if could_catch == 0 else
            "clinched" if could_catch < spots else
            "eliminated" if surely_ahead >= spots else ""
        )
    return out


def playoff_alerts(before: dict[str, str], after: dict[str, str], names: dict[str, str]) -> list[str]:
    """What changed this week: newly clinched or eliminated teams."""
    text = {"clinched_top_seed": "clinched the #1 seed", "clinched": "clinched a playoff spot", "eliminated": "was eliminated from playoff contention"}
    return [f"{names[tid]} {text[s]}" for tid, s in after.items() if s and s != before.get(tid) and tid in names]
