"""The title race for a head-to-head points league: how likely each team is to make the playoffs, earn a bye and win it all, and
which trades move your odds the most. Pure functions; `daily.py` feeds them ESPN's data.

Each team's strength is what its roster's best daily lineups score in each remaining week (and each playoff round), scaled to
what teams actually score (injuries, rest, slumps: `calibrate`), plus what its streaming adds (`PER_ACQUISITION` points for each
acquisition it uses). Weeks are drawn around that with `WEEK_SPREAD`, and each season draws how good every team really is
(`FORM_SPREAD`), so a team that's better on paper doesn't win every simulated week.
"""

from __future__ import annotations

import itertools
import math
import random
import statistics
from dataclasses import dataclass, field

PER_ACQUISITION = 45.0  # points a streamed acquisition adds: this league's streaming team beat its roster by ~150 a week on ~3 a week
MAX_PER_ACQUISITION = 80.0  # a cap on that, since a few weeks of luck look like streaming
WEEK_SPREAD = 150.0  # standard deviation of a team's weekly score around its expectation (this league's teams: 95-205)
FORM_SPREAD = 0.05  # how far a team's real level can sit from its expectation, as a share, for a whole season
DEFAULT_RATIO = 0.80  # what teams score next to their healthy roster's best lineups, before any weeks are played
PERCEIVED_FLOOR = 20.0  # a player's trade value as other managers see it: (points a game - this)^2, so stars count for more
FAIR_LOW, FAIR_HIGH = 1.05, 1.8  # a package worth this many times the star (as they see it) gets a look, without overpaying wildly
INJURED_DISCOUNT = 0.7  # a star out 10+ more days is worth this much less to a manager playing for this week
THEIR_LOSS_LIMIT = -150.0  # points (season and playoffs, their own scoring) a partner can lose on a deal and still say yes


@dataclass
class Team:
    id: int
    name: str
    wins: float  # this season so far (a tie is half a win)
    points_for: float
    weeks: dict[int, float]  # expected score in each regular-season week still to play
    rounds: list[float]  # expected score in each playoff round
    now: float | None = None  # expected final score of the week in progress (current score + the rest), None if not playing


@dataclass
class Odds:
    playoffs: float
    bye: float
    title: float
    seed: float  # average seed


@dataclass
class Season:
    teams: dict[int, Team]
    schedule: list[tuple[int, int, int]]  # (week, home, away) for the weeks still to play
    current: list[tuple[int, int]] = field(default_factory=list)  # this week's matchups, decided by Team.now
    playoff_teams: int = 6
    reseed: bool = False


def calibrate(actual: dict[int, list[float]], model: dict[int, float], streams: set[int]) -> float:
    """What teams really score next to their roster's healthy best lineups: the median over teams that hardly stream (streaming adds
    points of its own) of their average week so far over the model's average week. DEFAULT_RATIO before any week is played."""
    ratios = [statistics.mean(actual[t]) / model[t] for t in actual if actual[t] and model.get(t) and t not in streams]
    return statistics.median(ratios) if ratios else DEFAULT_RATIO


def acquisition_worth(actual: list[float], expected: float, rate: float) -> float:
    """Points one acquisition has added: how far a team's weeks so far ran above its roster's calibrated expectation, per acquisition
    a week (0 to MAX_PER_ACQUISITION). PER_ACQUISITION before any week is played."""
    if not actual or rate <= 0:
        return PER_ACQUISITION if not actual else 0.0
    return min(MAX_PER_ACQUISITION, max(0.0, (statistics.mean(actual) - expected) / rate))


def bracket_order(size: int) -> list[int]:
    """Seeds in bracket order for a single-elimination bracket of `size` (a power of two): 1 v size, then the winners meet
    the way seeds 1 and 2 only meet in the final."""
    order = [1]
    while len(order) < size:
        n = len(order) * 2
        order = [s for seed in order for s in (seed, n + 1 - seed)]
    return order


def play_bracket(seeds: list[int], rounds: int, play, reseed: bool = False) -> int:
    """The champion of a single-elimination bracket over `rounds` rounds. Seeds past the bracket's size (2^rounds) are byes: the
    seed they'd face walks through. `play(a, b, r)` returns the winner of round r. With `reseed`, the best seed left meets the worst."""
    size = 2 ** rounds
    slots = [seeds[s - 1] if s <= len(seeds) else None for s in bracket_order(size)]
    rank = {t: i for i, t in enumerate(seeds)}
    for r in range(rounds):
        if reseed and r:
            alive = sorted((t for t in slots if t is not None), key=rank.get)
            slots = [t for i in range(len(alive) // 2) for t in (alive[i], alive[-1 - i])]
        nxt = []
        for a, b in zip(slots[::2], slots[1::2]):
            nxt.append(a if b is None else b if a is None else play(a, b, r))
        slots = nxt
    return slots[0]


def simulate(season: Season, n: int = 4000, seed: int = 1, week_spread: float = WEEK_SPREAD, form_spread: float = FORM_SPREAD) -> dict[int, Odds]:
    """Play out the rest of the season `n` times: this week, the remaining weeks, seeding (wins, then points for) and the bracket."""
    rng = random.Random(seed)
    ids = list(season.teams)
    made, bye, title, seed_sum = ({t: 0.0 for t in ids} for _ in range(4))
    rounds = max((len(t.rounds) for t in season.teams.values()), default=0)
    byes = 2 ** rounds - season.playoff_teams if rounds else 0
    for _ in range(n):
        form = {t: rng.gauss(1.0, form_spread) for t in ids}
        wins = {t: season.teams[t].wins for t in ids}
        pf = {t: season.teams[t].points_for for t in ids}
        for h, a in season.current:  # ESPN's points for already count this week's points so far, so only the winner is drawn
            sh = rng.gauss((season.teams[h].now or 0.0) * form[h], week_spread * 0.5)  # part of the week is already in
            sa = rng.gauss((season.teams[a].now or 0.0) * form[a], week_spread * 0.5)
            wins[h if sh > sa else a] += 1
        for w, h, a in season.schedule:
            sh = rng.gauss(season.teams[h].weeks.get(w, 0.0) * form[h], week_spread)
            sa = rng.gauss(season.teams[a].weeks.get(w, 0.0) * form[a], week_spread)
            pf[h] += sh
            pf[a] += sa
            wins[h if sh > sa else a] += 1
        order = sorted(ids, key=lambda t: (-wins[t], -pf[t]))
        for i, t in enumerate(order):
            seed_sum[t] += i + 1
        seeds = order[:season.playoff_teams]
        for t in seeds:
            made[t] += 1
        for t in seeds[:byes]:
            bye[t] += 1
        if rounds:
            def play(x, y, r):
                tx, ty = season.teams[x], season.teams[y]
                spread = week_spread * math.sqrt(2)  # a playoff round is usually two weeks
                return x if rng.gauss(tx.rounds[r] * form[x], spread) > rng.gauss(ty.rounds[r] * form[y], spread) else y
            title[play_bracket(seeds, rounds, play, season.reseed)] += 1
    return {t: Odds(made[t] / n, bye[t] / n, title[t] / n, seed_sum[t] / n) for t in ids}


def perceived(ppg: float, out_days: int = 0) -> float:
    """A player's trade value the way a manager who doesn't stream sees it: stars count for much more than their points (two
    35s don't make a 50), and a star out for a while counts for less to someone playing for this week."""
    v = max(0.0, ppg - PERCEIVED_FLOOR) ** 2
    return v * (INJURED_DISCOUNT if out_days >= 10 else 1.0)


@dataclass
class Offer:
    partner: int
    get: int  # player id
    give: tuple[int, ...]  # player ids


def offers(mine: dict[int, tuple[float, int]], theirs: dict[int, dict[int, tuple[float, int]]], min_star: float, sizes=(2, 3),
           quick=None, per_star: int = 3) -> list[Offer]:
    """Consolidation offers: two or three of your players for one of theirs who scores `min_star`+ a game, that the other manager
    would look at (`perceived` value between FAIR_LOW and FAIR_HIGH times the star's). Players are {id: (points a game, days out)}.
    `quick(offer)` scores an offer cheaply for you; the best `per_star` for each star are kept."""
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
