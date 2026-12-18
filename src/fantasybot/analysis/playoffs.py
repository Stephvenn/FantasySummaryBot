"""Monte Carlo playoff odds."""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations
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


MAX_SCENARIO_GAMES = 14
MAX_CONDITIONS = 3
MAX_WAYS = 3
SCENARIO_NOTE = ("Exact: every way the remaining regular-season games can go was checked (tied games aside). Each line gives "
                 "the simplest results of next week's games that settle it, whatever the scores and whatever happens after, so state "
                 "it as fact. A team with no line has already settled its spot (its `playoff_status` in `standings`) "
                 "or can't settle it next week on wins and losses alone.")


def clinch_scenarios(info: LeagueInfo, teams: list[Team], schedule: list[Matchup], through_week: int) -> dict | None:
    """In the last two regular-season weeks, the results of next week's games that settle each open playoff spot whatever happens after."""
    weeks_left = info.reg_season_weeks - through_week
    games = sorted(remaining_games(schedule, through_week, info.reg_season_weeks), key=lambda m: m.week)
    if weeks_left not in (1, 2) or info.median_wins or not games or len(games) > MAX_SCENARIO_GAMES:
        return None
    at = {t.id: i for i, t in enumerate(teams)}
    if any(s.team_id not in at for m in games for s in m.sides):
        return None
    spots = min(info.playoff_teams, len(teams))
    division = info.seeding.division_index([t.id for t in teams])
    now = np.array([t.wins + 0.5 * t.ties for t in teams])
    open_now = clinch_status(info, teams, schedule, through_week)
    home_won = (np.arange(2 ** len(games))[:, None] >> np.arange(len(games))) & 1
    final = np.tile(now, (len(home_won), 1))
    for g, m in enumerate(games):
        final[:, at[m.home.team_id]] += home_won[:, g]
        final[:, at[m.away.team_id]] += 1 - home_won[:, g]
    codes = _settle(final, final, division, spots)
    asks = [(t, verb, hit) for t in teams if not open_now[t.id]
            for verb, hit in (("clinches a playoff spot", codes[:, at[t.id]] >= CLINCHED), ("is eliminated", codes[:, at[t.id]] == ELIMINATED))
            if hit.any()]
    lines = []
    next_week = sum(m.week == games[0].week for m in games)
    for (t, verb, _), ways in zip(asks, _sufficient(home_won, next_week, [hit for _, _, hit in asks])):
        others = [t.id not in (m.home.team_id, m.away.team_id) for m in games]
        ways.sort(key=lambda way: (len(way), min(others[g] for g, _ in way)))
        if ways:
            phrases = [" and ".join(_phrase(games[g], bool(v), t.id, teams) for g, v in sorted(way, key=lambda x: others[x[0]]))
                       for way in ways[:MAX_WAYS]]
            lines.append(f"{t.name} {verb} with " + ", or with ".join(phrases) + ".")
    return {"note": SCENARIO_NOTE, "scenarios": lines} if lines else None


def _sufficient(home_won: np.ndarray, first: int, hits: list[np.ndarray]) -> list[list[tuple[tuple[int, int], ...]]]:
    """For each of `hits`, the smallest sets of results among the `first` games (game index, home won) that make it true however every other game goes."""
    found: list[list[tuple[tuple[int, int], ...]]] = [[] for _ in hits]
    for size in range(1, MAX_CONDITIONS + 1):
        for gs in combinations(range(first), size):
            key = home_won[:, list(gs)] @ (1 << np.arange(size))
            total = np.bincount(key, minlength=2 ** size)
            for hit, ways in zip(hits, found):
                good = np.bincount(key, weights=hit, minlength=2 ** size)
                for k in np.flatnonzero(good == total):
                    way = tuple((g, int(k >> j) & 1) for j, g in enumerate(gs))
                    if not any(set(f) <= set(way) for f in ways):
                        ways.append(way)
    return found


def _phrase(m: Matchup, home_won: bool, team_id: str, teams: list[Team]) -> str:
    names = {t.id: t.name for t in teams}
    winner, loser = (m.home.team_id, m.away.team_id) if home_won else (m.away.team_id, m.home.team_id)
    if team_id in (winner, loser):
        return "a win" if team_id == winner else "a loss"
    return f"a {names[winner]} win over {names[loser]}"


def playoff_alerts(before: dict[str, str], after: dict[str, str], names: dict[str, str]) -> list[str]:
    """What changed this week: newly clinched or eliminated teams."""
    text = {"clinched_top_seed": "clinched the #1 seed", "clinched": "clinched a playoff spot", "eliminated": "was eliminated from playoff contention"}
    return [f"{names[tid]} {text[s]}" for tid, s in after.items() if s and s != before.get(tid) and tid in names]
