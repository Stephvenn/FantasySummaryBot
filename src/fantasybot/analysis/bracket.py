"""Single-elimination brackets, fixed (no reseeding), with byes for the top seeds.

The winners bracket sends each game's winner on and crowns the winner of the final. The loser's bracket is the same shape
for the teams that missed the playoffs, seeded worst first, and sends each game's loser on: the loser of its final
finishes last. On an exact tie the lower seed number moves on: the better seed in the winners bracket, the worse in the
loser's bracket.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Literal

import numpy as np

from .title_race import bracket_order

Kind = Literal["winners", "losers"]


@dataclass(frozen=True)
class Entry:
    seed: int
    team: str


@dataclass(frozen=True, eq=False)
class Game:
    kind: Kind
    round: int
    week: int
    a: Entry | Game
    b: Entry | Game
    scores: dict[tuple[int, str], float] = field(repr=False)
    final_weeks: frozenset[int] = field(repr=False)

    def team(self, side: Entry | Game) -> Entry | None:
        return side if isinstance(side, Entry) else side.moves_on

    @property
    def teams(self) -> tuple[Entry | None, Entry | None]:
        return self.team(self.a), self.team(self.b)

    def score(self, e: Entry | None) -> float | None:
        return self.scores.get((self.week, e.team)) if e else None

    @property
    def started(self) -> bool:
        return any(self.score(e) for e in self.teams)

    @property
    def final(self) -> bool:
        a, b = self.teams
        return a is not None and b is not None and self.week in self.final_weeks and None not in (self.score(a), self.score(b))

    @property
    def moves_on(self) -> Entry | None:
        if not self.final:
            return None
        a, b = self.teams
        sa, sb = self.score(a), self.score(b)
        if sa == sb:
            return a if a.seed < b.seed else b
        a_won = sa > sb
        return a if a_won == (self.kind == "winners") else b

    @property
    def done(self) -> Entry | None:
        """The team whose bracket is over: eliminated from the winners bracket, safe in the loser's bracket."""
        if not (on := self.moves_on):
            return None
        a, b = self.teams
        return b if on == a else a


@dataclass(frozen=True)
class Bracket:
    kind: Kind
    seeds: list[Entry]
    byes: list[Entry]
    games: list[Game]

    @property
    def end(self) -> Entry | None:
        """The champion, or the team that finished last."""
        return self.games[-1].moves_on if self.games else None

    @property
    def done(self) -> list[Entry]:
        return [g.done for g in self.games if g.done]

    @property
    def alive(self) -> list[Entry]:
        if self.end:
            return [self.end] if self.kind == "winners" else []
        out = set(self.done)
        return [e for e in self.seeds if e not in out]

    def games_in(self, week: int) -> list[Game]:
        return [g for g in self.games if g.week == week]


def play(kind: Kind, seeds: list[str], first_week: int, scores: dict[tuple[int, str], float], final_weeks: set[int]) -> Bracket:
    """`seeds` lists team ids in seed order: best first for the winners bracket, worst first for the loser's bracket."""
    entries = [Entry(i, t) for i, t in enumerate(seeds, 1)]
    if len(entries) < 2:
        return Bracket(kind, entries, [], [])
    rounds = math.ceil(math.log2(len(entries)))
    slots: list[Entry | Game | None] = [entries[s - 1] if s <= len(entries) else None for s in bracket_order(2 ** rounds)]
    byes = [s for i, s in enumerate(slots) if isinstance(s, Entry) and slots[i ^ 1] is None]
    games: list[Game] = []
    frozen = frozenset(final_weeks)
    for r in range(rounds):
        nxt: list[Entry | Game | None] = []
        for x, y in zip(slots[0::2], slots[1::2]):
            if x is None or y is None:
                nxt.append(x if y is None else y)
                continue
            g = Game(kind, r + 1, first_week + r, x, y, scores, frozen)
            games.append(g)
            nxt.append(g)
        slots = nxt
    return Bracket(kind, entries, byes, games)


def end_odds(bracket: Bracket, chance: Callable[[Game], float | None], mean: dict[str, float], sd: float,
             n: int = 20_000, seed: int = 7) -> dict[str, float]:
    """Each team's chance (0-100) of being the bracket's end: champion, or last place.

    A finished game keeps its result. `chance(game)` gives the probability that side `a` outscores side `b` in a game being
    played now (None when it can't say); every other game draws each team's score from its `mean` and the spread `sd`.
    """
    ids = sorted({e.team for e in bracket.seeds})
    index = {t: i for i, t in enumerate(ids)}
    rng = np.random.default_rng(seed)
    mu = np.array([mean.get(t, 0.0) for t in ids])
    moved: dict[int, np.ndarray] = {}

    def side(s: Entry | Game) -> np.ndarray:
        return np.full(n, index[s.team]) if isinstance(s, Entry) else moved[id(s)]

    for g in bracket.games:
        if g.final:
            moved[id(g)] = np.full(n, index[g.moves_on.team])
            continue
        a, b = side(g.a), side(g.b)
        p = chance(g) if all(g.teams) else None
        if p is not None:
            a_won = rng.random(n) < p
        else:
            a_won = mu[a] + sd * rng.standard_normal(n) > mu[b] + sd * rng.standard_normal(n)
        moved[id(g)] = np.where(a_won == (g.kind == "winners"), a, b)
    if not bracket.games:
        return {}
    counts = np.bincount(moved[id(bracket.games[-1])], minlength=len(ids))
    return {t: round(100 * counts[index[t]] / n, 1) for t in ids}


LABELS = {
    "winners": {"prefix": "", "done": "eliminated", "end": "champion"},
    "losers": {"prefix": "L", "done": "safe", "end": "last_place"},
}


def _seeds(g: Game, side: Entry | Game) -> list[int]:
    """The seeds a slot's team can still be."""
    e = g.team(side)
    return [e.seed] if e else sorted(_seeds(side, side.a) + _seeds(side, side.b))


def _describe(g: Game, side: Entry | Game, names: dict[str, str], prefix: str, verb: str) -> str:
    e = g.team(side)
    if e:
        return f"{prefix}{e.seed} {names[e.team]}"
    return f"({verb} of week {side.week}: {_describe(side, side.a, names, prefix, verb)} vs {_describe(side, side.b, names, prefix, verb)})"


def _candidates(g: Game, side: Entry | Game) -> list[str]:
    """The teams a slot can still hold, in bracket order."""
    e = g.team(side)
    return [e.team] if e else _candidates(side, side.a) + _candidates(side, side.b)


def _side(g: Game, side: Entry | Game, names: dict[str, str], position: dict[int, tuple[int, int]]) -> dict:
    prefix = LABELS[g.kind]["prefix"]
    verb = "winner" if g.kind == "winners" else "loser"
    e = g.team(side)
    if e is None:
        n, of = position[id(side)]
        return {"from": _describe(g, side, names, prefix, verb)[1:-1],
                "short": f"{verb} " + "/".join(f"{prefix}{s}" for s in _seeds(g, side)),
                "candidates": [names[t] for t in _candidates(g, side)],
                "feeder": {"round": side.round, "game": n, "games_in_round": of, "verb": verb}}
    out = {"seed": f"{prefix}{e.seed}", "team": names[e.team]}
    if g.started and (s := g.score(e)) is not None:
        out["score"] = round(s, 2)
    return out


RULES = {
    "winners": "The playoff bracket, seeded best first. The winner of each game advances and the loser is eliminated. The top seeds "
               "get the round-one byes, and the bracket is fixed (no reseeding). The winner of the final is the champion. On an exact "
               "tie, the better seed (lower number) advances.",
    "losers": "The Toilet Bowl. The teams that missed the playoffs play this bracket, seeded worst first (L1 finished last in the regular season). "
              "The LOSER of each game advances; the winner is safe and out of it. The worst seeds get the round-1 byes. "
              "The loser of the final round finishes last in the league. On an exact tie, the worse seed (lower L number) advances. "
              "These are the only Toilet Bowl games: ignore the platform's own consolation matchups, which don't count.",
}


def facts(bracket: Bracket, names: dict[str, str], records: dict[str, str]) -> dict:
    """The bracket for the writer: every game so far and to come, who is done, who is still alive and how it ended."""
    labels = LABELS[bracket.kind]
    prefix = labels["prefix"]
    games = []
    rounds = [g.round for g in bracket.games]
    position = {id(g): (rounds[:i].count(g.round) + 1, rounds.count(g.round)) for i, g in enumerate(bracket.games)}
    for g in bracket.games:
        row = {"round": g.round, "week": g.week, "is_final_round": g is bracket.games[-1],
               "teams": [_side(g, s, names, position) for s in (g.a, g.b)]}
        known = all(t is not None for t in g.teams)
        if g.final:
            row["status"] = "final"
            row["advances"] = names[g.moves_on.team]
            row[labels["done"]] = names[g.done.team]
            row["margin"] = round(abs(g.score(g.teams[0]) - g.score(g.teams[1])), 2)
        elif known and g.started:
            row["status"] = "in progress"
        else:
            row["status"] = "upcoming" if known else "waiting on an earlier round"
        games.append(row)
    out = {
        "rules": RULES[bracket.kind],
        "seeds": [{"seed": f"{prefix}{e.seed}", "team": names[e.team], "record": records.get(e.team, "")} for e in bracket.seeds],
        "round_one_byes": [{"seed": f"{prefix}{e.seed}", "team": names[e.team]} for e in bracket.byes],
        "games": games,
        labels["done"]: [names[e.team] for e in bracket.done],
        "still_alive": [names[e.team] for e in bracket.alive],
    }
    if bracket.end:
        out[labels["end"]] = names[bracket.end.team]
    return out
