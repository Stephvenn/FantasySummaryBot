"""The title race for a head-to-head points league."""

from __future__ import annotations

import itertools
import math
import statistics
from dataclasses import dataclass, field

import numpy as np

from .sim import incidence

PER_ACQUISITION = 45.0
MAX_PER_ACQUISITION = 80.0
WEEK_SPREAD = 150.0
FORM_SPREAD = 0.05
DEFAULT_RATIO = 0.80
PERCEIVED_FLOOR = 20.0
FAIR_LOW, FAIR_HIGH = 1.05, 1.8
INJURED_DISCOUNT = 0.7
THEIR_LOSS_LIMIT = -150.0


@dataclass
class Team:
    id: int
    name: str
    wins: float
    points_for: float
    weeks: dict[int, float]
    rounds: list[float]
    now: float | None = None


@dataclass
class Odds:
    playoffs: float
    bye: float
    title: float
    seed: float


@dataclass
class Season:
    teams: dict[int, Team]
    schedule: list[tuple[int, int, int]]
    current: list[tuple[int, int]] = field(default_factory=list)
    playoff_teams: int = 6
    reseed: bool = False


def calibrate(actual: dict[int, list[float]], model: dict[int, float], streams: set[int]) -> float:
    """What teams really score next to their roster's healthy best lineups."""
    ratios = [statistics.mean(actual[t]) / model[t] for t in actual if actual[t] and model.get(t) and t not in streams]
    return statistics.median(ratios) if ratios else DEFAULT_RATIO


def acquisition_worth(actual: list[float], expected: float, rate: float) -> float:
    """Points one acquisition has added."""
    if not actual or rate <= 0:
        return PER_ACQUISITION if not actual else 0.0
    return min(MAX_PER_ACQUISITION, max(0.0, (statistics.mean(actual) - expected) / rate))


def bracket_order(size: int) -> list[int]:
    """Seeds in bracket order for a single-elimination bracket of `size` (a power of two)."""
    order = [1]
    while len(order) < size:
        n = len(order) * 2
        order = [s for seed in order for s in (seed, n + 1 - seed)]
    return order


def play_bracket(seeds: np.ndarray, rounds: int, play, reseed: bool = False) -> np.ndarray:
    """The champion of each row's single-elimination bracket over `rounds` rounds."""
    n, k = seeds.shape
    rows = np.arange(n)[:, None]
    slots = np.full((n, 2 ** rounds), -1)
    for j, s in enumerate(bracket_order(2 ** rounds)):
        if s <= k:
            slots[:, j] = seeds[:, s - 1]
    if reseed:
        rank = np.full((n, int(seeds.max(initial=0)) + 1), k)
        rank[rows, seeds] = np.arange(k)
    for r in range(rounds):
        if reseed and r:
            m = int((slots[0] >= 0).sum())
            key = np.where(slots >= 0, np.take_along_axis(rank, slots.clip(0), 1), k + 1)
            alive = np.take_along_axis(slots, np.argsort(key, axis=1, kind="stable"), 1)
            slots = alive[:, [x for i in range(m // 2) for x in (i, m - 1 - i)]]
        x, y = slots[:, 0::2], slots[:, 1::2]
        slots = np.where(y < 0, x, np.where(x < 0, y, play(x, y, r)))
    return slots[:, 0]


def simulate(season: Season, n: int = 4000, seed: int = 1, week_spread: float = WEEK_SPREAD, form_spread: float = FORM_SPREAD) -> dict[int, Odds]:
    """Play out the rest of the season `n` times."""
    rng = np.random.default_rng(seed)
    ids = list(season.teams)
    teams = [season.teams[t] for t in ids]
    at = {t: i for i, t in enumerate(ids)}
    count = len(ids)
    form = 1.0 + rng.standard_normal((n, count)) * form_spread
    wins = np.tile(np.array([t.wins for t in teams], float), (n, 1))
    pf = np.tile(np.array([t.points_for for t in teams], float), (n, 1))
    for games, spread, now in ((season.current, week_spread * 0.5, True), ([(w, h, a) for w, h, a in season.schedule], week_spread, False)):
        if not games:
            continue
        home, away = [at[g[-2]] for g in games], [at[g[-1]] for g in games]
        if now:
            mh = np.array([teams[i].now or 0.0 for i in home])
            ma = np.array([teams[i].now or 0.0 for i in away])
        else:
            mh = np.array([teams[i].weeks.get(g[0], 0.0) for i, g in zip(home, games)])
            ma = np.array([teams[i].weeks.get(g[0], 0.0) for i, g in zip(away, games)])
        sh = mh * form[:, home] + rng.standard_normal((n, len(games))) * spread
        sa = ma * form[:, away] + rng.standard_normal((n, len(games))) * spread
        h, a = incidence(home, count), incidence(away, count)
        won = sh > sa
        wins += won @ h + ~won @ a
        if not now:
            pf += sh @ h + sa @ a
    order = np.lexsort((-pf, -wins))
    place = np.empty_like(order)
    place[np.arange(n)[:, None], order] = np.arange(1, count + 1)
    seeds = order[:, :season.playoff_teams]
    rounds = max((len(t.rounds) for t in teams), default=0)
    byes = 2 ** rounds - season.playoff_teams if rounds else 0
    title = np.zeros(count)
    if rounds:
        level = np.array([list(t.rounds) + [0.0] * (rounds - len(t.rounds)) for t in teams])
        spread = week_spread * math.sqrt(2)
        rows = np.arange(n)[:, None]

        def play(x, y, r):
            sx = level[x, r] * form[rows, x] + rng.standard_normal(x.shape) * spread
            sy = level[y, r] * form[rows, y] + rng.standard_normal(y.shape) * spread
            return np.where(sx > sy, x, y)
        champ = play_bracket(seeds, rounds, play, season.reseed)
        title = np.bincount(champ[champ >= 0], minlength=count)
    made = np.bincount(seeds.ravel(), minlength=count)
    bye = np.bincount(seeds[:, :byes].ravel(), minlength=count)
    seed_sum = place.sum(axis=0)
    return {t: Odds(float(made[i] / n), float(bye[i] / n), float(title[i] / n), float(seed_sum[i] / n)) for i, t in enumerate(ids)}


def perceived(ppg: float, out_days: int = 0) -> float:
    """A player's trade value the way a manager who doesn't stream sees it."""
    v = max(0.0, ppg - PERCEIVED_FLOOR) ** 2
    return v * (INJURED_DISCOUNT if out_days >= 10 else 1.0)


@dataclass
class Offer:
    partner: int
    get: int
    give: tuple[int, ...]


def offers(mine: dict[int, tuple[float, int]], theirs: dict[int, dict[int, tuple[float, int]]], min_star: float, sizes=(2, 3),
           quick=None, per_star: int = 3) -> list[Offer]:
    """Consolidation offers: two or three of your players for one of theirs who scores `min_star`+ a game, that the other manager would look at (`perceived` value between FAIR_LOW and FAIR_HIGH times the star's)."""
    out = []
    for partner, roster in theirs.items():
        for star, (ppg, out_days) in roster.items():
            if ppg < min_star:
                continue
            want = perceived(ppg, out_days)
            found = []
            for k in sizes:
                for give in itertools.combinations(mine, k):
                    v = sum(perceived(*mine[p]) for p in give)
                    if FAIR_LOW * want <= v <= FAIR_HIGH * want:
                        found.append(Offer(partner, star, give))
            if quick:
                found.sort(key=quick, reverse=True)
            out += found[:per_star]
    return out
