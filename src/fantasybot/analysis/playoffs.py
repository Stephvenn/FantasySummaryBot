"""Monte Carlo playoff odds."""

from __future__ import annotations

from collections import defaultdict
from statistics import mean, pstdev

import numpy as np

from ..models import LeagueInfo, Matchup, Team
from .sim import incidence
from .standings import head_to_head, rank, standings_order
from .weekly import remaining_games, scores_by_team


ROSTER_WEIGHT = 0.25
SEED = 42
ROSTER_MISS = 0.06


def playoff_odds(
    info: LeagueInfo,
    teams: list[Team],
    schedule: list[Matchup],
    through_week: int,
    sims: int = 10_000,
    strength: dict[str, float] | None = None,
    roster: dict[str, dict[int, float]] | None = None,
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

    blend = ROSTER_WEIGHT if roster and all(t.id in roster for t in teams) else 0.0
    at = {t.id: i for i, t in enumerate(teams)}
    count = len(teams)
    start_wins = [t.wins + 0.5 * t.ties for t in teams]
    start_pf = [t.points_for for t in teams]
    by_week: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for m in remaining_games(schedule, through_week, info.reg_season_weeks):
        by_week[m.week].append((at[m.home.team_id], at[m.away.team_id]))
    weeks = list(by_week.items())
    n_teams = min(info.playoff_teams, len(teams))
    rng = np.random.default_rng(SEED)
    wins = np.tile(np.array(start_wins, float), (sims, 1))
    pf = np.tile(np.array(start_pf, float), (sims, 1))
    division = info.seeding.division_index([t.id for t in teams])
    by_points = not division and info.seeding.tiebreaks[0] == "points_for"
    if not by_points:
        base_wins, games_between = head_to_head([t.id for t in teams], schedule, through_week)
        h2h = np.tile(base_wins, (sims, 1, 1))
        for games in by_week.values():
            for x, y in games:
                games_between[x, y] += 1
                games_between[y, x] += 1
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
        if not by_points:
            h2h[:, home, away] += won
            h2h[:, away, home] += ~won
        if points:
            pf += sa @ h + sb @ a
            half = len(games)
            if info.median_wins and half:
                cols = np.array(home + away)
                top = np.argpartition(-np.hstack((sa, sb)), half - 1, axis=1)[:, :half]
                wins[np.arange(sims)[:, None], cols[top]] += 1
    if by_points:
        order = np.lexsort((-pf, -wins))
    else:
        pa = [t.points_against for t in teams]
        order = np.array([rank(wins[i], pf[i], pa, h2h[i], games_between, info.seeding, division) for i in range(sims)])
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


TOP_SEED, CLINCHED, OPEN, ELIMINATED = 2, 1, 0, -1
STATUS = {TOP_SEED: "clinched_top_seed", CLINCHED: "clinched", OPEN: "", ELIMINATED: "eliminated"}


def _settle(now: np.ndarray, best: np.ndarray, division: list[int], spots: int) -> np.ndarray:
    """Each team's status code per row of banked (`now`) and reachable (`best`) wins, never placing a team ahead of one it could tie."""
    count = now.shape[1]
    others = ~np.eye(count, dtype=bool)
    catch = (best[:, None, :] >= now[:, :, None]) & others
    ahead = (now[:, None, :] > best[:, :, None]) & others
    could = catch.sum(axis=2)
    if division:
        d = np.array(division)
        mates = (d[:, None] == d[None, :]) & others
        wins_division = ~(catch & mates).any(axis=2)
        can_win_division = ~(ahead & mates).any(axis=2)
        divisions_ahead = sum(ahead[:, :, d == x].any(axis=2) for x in set(division))
        surely_out = ahead.sum(axis=2) - divisions_ahead
        wildcards = spots - len(set(division))
    else:
        wins_division = can_win_division = np.zeros_like(could, dtype=bool)
        surely_out = ahead.sum(axis=2)
        wildcards = spots
    return np.select([could == 0, wins_division | (could < wildcards), ~can_win_division & (surely_out >= wildcards)],
                     [TOP_SEED, CLINCHED, ELIMINATED], OPEN)


def clinch_status(info: LeagueInfo, teams: list[Team], schedule: list[Matchup], through_week: int) -> dict[str, str]:
    """Mathematical (not simulated) playoff status by team id: "clinched_top_seed", "clinched", "eliminated" or ""."""
    remaining = defaultdict(int)
    for m in remaining_games(schedule, through_week, info.reg_season_weeks):
        remaining[m.home.team_id] += 1
        remaining[m.away.team_id] += 1
    weeks_left = max(info.reg_season_weeks - through_week, 0)
    spots = min(info.playoff_teams, len(teams))
    if not weeks_left:
        order = standings_order(teams, schedule, through_week, info.seeding)
        return {t.id: "clinched_top_seed" if i == 0 else "clinched" if i < spots else "eliminated" for i, t in enumerate(order)}
    now = np.array([[t.wins + 0.5 * t.ties for t in teams]])
    best = now + np.array([[remaining[t.id] + (weeks_left if info.median_wins else 0) for t in teams]])
    codes = _settle(now, best, info.seeding.division_index([t.id for t in teams]), spots)[0]
    return {t.id: STATUS[int(c)] for t, c in zip(teams, codes)}


def playoff_alerts(before: dict[str, str], after: dict[str, str], names: dict[str, str]) -> list[str]:
    """What changed this week: newly clinched or eliminated teams."""
    text = {"clinched_top_seed": "clinched the #1 seed", "clinched": "clinched a playoff spot", "eliminated": "was eliminated from playoff contention"}
    return [f"{names[tid]} {text[s]}" for tid, s in after.items() if s and s != before.get(tid) and tid in names]
