"""The loser's bracket: the teams that missed the playoffs play a bracket shaped like the winners bracket, where the loser of each game advances and the loser of the final finishes last."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .title_race import bracket_order


@dataclass(frozen=True)
class Entry:
    seed: int
    team: str


@dataclass(frozen=True)
class Game:
    round: int
    week: int
    a: Entry | Game
    b: Entry | Game
    scores: dict[tuple[int, str], float]
    final_weeks: frozenset[int]

    def team(self, side: Entry | Game) -> Entry | None:
        return side if isinstance(side, Entry) else side.loser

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
    def loser(self) -> Entry | None:
        """The team that advances: the lower score, or the worse seed on an exact tie."""
        if not self.final:
            return None
        a, b = self.teams
        sa, sb = self.score(a), self.score(b)
        if sa == sb:
            return a if a.seed < b.seed else b
        return a if sa < sb else b

    @property
    def winner(self) -> Entry | None:
        if not (lost := self.loser):
            return None
        a, b = self.teams
        return b if lost == a else a


@dataclass(frozen=True)
class Bracket:
    seeds: list[Entry]
    byes: list[Entry]
    games: list[Game]

    @property
    def last_place(self) -> Entry | None:
        return self.games[-1].loser if self.games else None

    @property
    def safe(self) -> list[Entry]:
        return [g.winner for g in self.games if g.winner]

    @property
    def alive(self) -> list[Entry]:
        """Teams that could still finish last."""
        if self.last_place:
            return []
        safe = set(self.safe)
        return [e for e in self.seeds if e not in safe]


def play(seeds: list[str], first_week: int, scores: dict[tuple[int, str], float], final_weeks: set[int]) -> Bracket:
    """`seeds` lists team ids worst first (L1 = last in the regular season). Byes go to the worst seeds, the way the winners bracket gives them to the best."""
    entries = [Entry(i, t) for i, t in enumerate(seeds, 1)]
    if len(entries) < 2:
        return Bracket(entries, [], [])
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
            g = Game(r + 1, first_week + r, x, y, scores, frozen)
            games.append(g)
            nxt.append(g)
        slots = nxt
    return Bracket(entries, byes, games)


def _seeds(g: Game, side: Entry | Game) -> list[int]:
    """The seeds a slot's team can still be."""
    e = g.team(side)
    return [e.seed] if e else sorted(_seeds(side, side.a) + _seeds(side, side.b))


def _describe(g: Game, side: Entry | Game, names: dict[str, str]) -> str:
    e = g.team(side)
    if e:
        return f"L{e.seed} {names[e.team]}"
    return f"(loser of week {side.week}: {_describe(side, side.a, names)} vs {_describe(side, side.b, names)})"


def _side(g: Game, side: Entry | Game, names: dict[str, str]) -> dict:
    e = g.team(side)
    if e is None:
        return {"from": _describe(g, side, names)[1:-1], "short": "loser " + "/".join(f"L{s}" for s in _seeds(g, side))}
    out = {"seed": f"L{e.seed}", "team": names[e.team]}
    if g.started and (s := g.score(e)) is not None:
        out["score"] = round(s, 2)
    return out


def facts(bracket: Bracket, names: dict[str, str], records: dict[str, str]) -> dict:
    """The bracket for the writer: every game so far and to come, who is safe, who is still alive and who finished last."""
    games = []
    for g in bracket.games:
        row = {"round": g.round, "week": g.week, "is_final_round": g is bracket.games[-1],
               "teams": [_side(g, s, names) for s in (g.a, g.b)]}
        known = all(t is not None for t in g.teams)
        if g.final:
            row["status"] = "final"
            row["advances"] = names[g.loser.team]
            row["safe"] = names[g.winner.team]
            row["margin"] = round(abs(g.score(g.teams[0]) - g.score(g.teams[1])), 2)
        elif known and g.started:
            row["status"] = "in progress"
        else:
            row["status"] = "upcoming" if known else "waiting on an earlier round"
        games.append(row)
    out = {
        "rules": "The teams that missed the playoffs play this bracket, seeded worst first (L1 finished last in the regular season). "
                 "The LOSER of each game advances; the winner is safe and out of it. The worst seeds get the round-1 byes. "
                 "The loser of the final round finishes last in the league. On an exact tie, the worse seed (lower L number) advances. "
                 "These are the only loser's-bracket games: ignore ESPN's own consolation matchups, which don't count.",
        "seeds": [{"seed": f"L{e.seed}", "team": names[e.team], "record": records.get(e.team, "")} for e in bracket.seeds],
        "round_one_byes": [{"seed": f"L{e.seed}", "team": names[e.team]} for e in bracket.byes],
        "games": games,
        "safe": [names[e.team] for e in bracket.safe],
        "still_alive": [names[e.team] for e in bracket.alive],
    }
    if bracket.last_place:
        out["last_place"] = names[bracket.last_place.team]
    return out
