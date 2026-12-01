"""Draft strategy: where you pick, who's likely to be there, and what to take.

Consensus values (values.py) stand in for ADP. The draft is simulated many times:
other managers take one of the best few players left, with some randomness and
sensible roster limits (no third tight end before they have a running back).
Your picks follow value over replacement: how much better a player is than what
every team can find at that position anyway, with a bonus for filling a starting
spot. The output says, for each of your picks, who is usually still there, what
the simulations took, and when each position's tiers run dry.
"""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from ..values import ValueBook
from .names import match
from .positions import CORE_POSITIONS, SLOT_ELIGIBLE

LATE_ONLY = {"K", "DEF"}  # no consensus values; take them with your last picks
DEFAULT_LINEUP = ("QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "K", "DEF")
NOISE = 0.15  # how far other managers stray from consensus
LOOKAHEAD = 8  # other managers choose among the best few players left
STARTER_BONUS = 0.25  # filling an empty starting spot is worth a quarter of the player's value
TIER_GAP = 0.12  # a 12% value drop between neighbours starts a new tier
SIMS = 300


@dataclass
class DraftSetup:
    teams: int
    rounds: int
    slot: int
    lineup: tuple[str, ...] = DEFAULT_LINEUP
    kind: str = "snake"  # or "linear"
    reversal_round: int = 0
    dynasty: bool = False
    superflex: bool = False
    ppr: float = 1.0

    def __post_init__(self):
        if not 1 <= self.slot <= self.teams:
            raise LookupError(f"draft slot must be between 1 and {self.teams}")

    @property
    def value_rounds(self) -> int:
        """Rounds spent on players with values (the rest go to kickers and defenses)."""
        return max(1, self.rounds - sum(s in LATE_ONLY for s in self.lineup))


@dataclass
class Prospect:
    id: str
    name: str
    position: str
    value: int
    age: float | None = None


@dataclass
class _Roster:
    players: list[Prospect] = field(default_factory=list)

    def count(self, pos: str) -> int:
        return sum(p.position == pos for p in self.players)


def slot_order(setup: DraftSetup, rnd: int) -> list[int]:
    forward = True
    if setup.kind == "snake":
        forward = rnd % 2 == 1
        if setup.reversal_round and rnd >= setup.reversal_round:
            forward = not forward
    slots = list(range(1, setup.teams + 1))
    return slots if forward else slots[::-1]


def pick_order(setup: DraftSetup, rounds: int | None = None) -> list[int]:
    """The slot on the clock at each overall pick (index 0 = pick 1)."""
    return [s for r in range(1, (rounds or setup.rounds) + 1) for s in slot_order(setup, r)]


def my_picks(setup: DraftSetup) -> list[tuple[int, int]]:
    """(round, overall pick) for every pick in your slot."""
    return [(i // setup.teams + 1, i + 1) for i, s in enumerate(pick_order(setup)) if s == setup.slot]


def build_pool(book: ValueBook, rookie_year: int | None = None) -> list[Prospect]:
    pool = [
        Prospect(id=pid, name=v.name, position=v.position, value=v.value, age=v.age)
        for pid, v in book.players.items()
        if v.position in CORE_POSITIONS and v.value > 0 and (rookie_year is None or v.rookie_year == rookie_year)
    ]
    return sorted(pool, key=lambda p: -p.value)


def find_prospect(pool: list[Prospect], query: str) -> Prospect:
    hits = match(query, pool, lambda p: p.name)
    if not hits:
        raise LookupError(f"no draftable player matching {query!r}")
    return max(hits, key=lambda p: p.value)


def _open_slots(lineup: tuple[str, ...], players: list[Prospect]) -> list[str]:
    """Starting slots still empty after placing these players (dedicated slots first, then the narrowest flex)."""
    open_slots = sorted(lineup, key=lambda s: len(SLOT_ELIGIBLE.get(s, ())) or 99)
    open_slots = [s for s in open_slots if s in SLOT_ELIGIBLE]
    for p in sorted(players, key=lambda p: -p.value):
        for s in open_slots:
            if p.position in SLOT_ELIGIBLE[s]:
                open_slots.remove(s)
                break
    return open_slots


def _caps(setup: DraftSetup) -> dict[str, int]:
    """Most players a sensible manager drafts at each position."""
    qbs = setup.lineup.count("QB") + setup.lineup.count("SUPER_FLEX")
    tes = setup.lineup.count("TE")
    return {"QB": qbs + 1, "TE": tes + 1, "RB": setup.rounds, "WR": setup.rounds}


def replacement_levels(pool: list[Prospect], setup: DraftSetup) -> dict[str, int]:
    """Value of the best player at each position who wouldn't start on any team."""
    open_slots = _open_slots(setup.lineup, []) * setup.teams
    open_slots.sort(key=lambda s: len(SLOT_ELIGIBLE[s]))
    bench: dict[str, int] = {}
    for p in pool:
        slot = next((s for s in open_slots if p.position in SLOT_ELIGIBLE[s]), None)
        if slot:
            open_slots.remove(slot)
        else:
            bench.setdefault(p.position, p.value)
    return {pos: bench.get(pos, 0) for pos in CORE_POSITIONS}


def tiers(pool: list[Prospect], pos: str, n: int = 3) -> list[list[Prospect]]:
    out: list[list[Prospect]] = []
    for p in (x for x in pool if x.position == pos):
        if out and out[-1][-1].value and (out[-1][-1].value - p.value) / out[-1][-1].value < TIER_GAP:
            out[-1].append(p)
        elif len(out) < n:
            out.append([p])
        else:
            break
    return out


class _Sim:
    def __init__(self, pool: list[Prospect], setup: DraftSetup, repl: dict[str, int], rng: random.Random):
        self.pool, self.setup, self.repl, self.rng, self.caps = pool, setup, repl, rng, _caps(setup)

    def _allowed(self, roster: _Roster, picks_left: int) -> set[str]:
        allowed = {pos for pos in CORE_POSITIONS if roster.count(pos) < self.caps[pos]}
        must = {s for s in _open_slots(self.setup.lineup, roster.players) if s in CORE_POSITIONS}
        return must if must and picks_left <= len(must) else allowed  # last chance to fill a starting spot

    def mine(self, avail: list[Prospect], roster: _Roster, picks_left: int) -> Prospect | None:
        allowed = self._allowed(roster, picks_left)
        open_slots = _open_slots(self.setup.lineup, roster.players)
        starts = {pos for pos in CORE_POSITIONS if any(pos in SLOT_ELIGIBLE[s] for s in open_slots)}
        best, best_score = None, None
        for p in avail[:40]:
            if p.position not in allowed:
                continue
            score = p.value - self.repl[p.position] + (STARTER_BONUS * p.value if p.position in starts else 0)
            if best_score is None or score > best_score:
                best, best_score = p, score
        return best

    def theirs(self, avail: list[Prospect], roster: _Roster, picks_left: int) -> Prospect | None:
        allowed = self._allowed(roster, picks_left)
        options = [p for p in avail if p.position in allowed][:LOOKAHEAD]
        return max(options, key=lambda p: p.value * self.rng.lognormvariate(0, NOISE), default=None)


def simulate(
    pool: list[Prospect], setup: DraftSetup, taken: set[str], rosters: dict[int, list[Prospect]], start: int, sims: int, seed: int
) -> tuple[dict[int, Counter], dict[int, Counter], dict[str, list[int]]]:
    """Returns, per your overall pick: how often each player was available, and how often you took each;
    plus every player's draft position in each simulation."""
    order = pick_order(setup, setup.value_rounds)
    repl = replacement_levels(pool, setup)
    available, chosen, drafted_at = defaultdict(Counter), defaultdict(Counter), defaultdict(list)
    rng = random.Random(seed)
    sim = _Sim(pool, setup, repl, rng)
    for _ in range(sims):
        avail = [p for p in pool if p.id not in taken]
        teams = {s: _Roster(list(rosters.get(s, []))) for s in range(1, setup.teams + 1)}
        for overall in range(start, len(order) + 1):
            slot = order[overall - 1]
            picks_left = order[overall - 1:].count(slot)
            if slot == setup.slot:
                available[overall].update(p.id for p in avail[:60])
                p = sim.mine(avail, teams[slot], picks_left)
                if p:
                    chosen[overall][p.id] += 1
            else:
                p = sim.theirs(avail, teams[slot], picks_left)
            if not p:
                continue
            avail.remove(p)
            teams[slot].players.append(p)
            drafted_at[p.id].append(overall)
    return available, chosen, drafted_at


def advance_to_my_pick(
    pool: list[Prospect], setup: DraftSetup, gone: set[str], rosters: dict[int, list[Prospect]], seed: int | None = None
) -> list[tuple[int, int, Prospect]]:
    """Mock draft: the other managers pick (like the simulation) until you're on the clock.
    Returns their picks as (overall pick, slot, player)."""
    order = pick_order(setup, setup.value_rounds)
    rng = random.Random(seed)
    sim = _Sim(pool, setup, replacement_levels(pool, setup), rng)
    avail = [p for p in pool if p.id not in gone]
    teams = {s: _Roster(list(rosters.get(s, []))) for s in range(1, setup.teams + 1)}
    made = []
    for overall in range(len(gone) + 1, len(order) + 1):
        slot = order[overall - 1]
        if slot == setup.slot:
            break
        p = sim.theirs(avail, teams[slot], order[overall - 1:].count(slot))
        if p:
            avail.remove(p)
            teams[slot].players.append(p)
            made.append((overall, slot, p))
    return made


def _fmt(p: Prospect) -> str:
    return f"{p.name} ({p.position}{f', {p.age:.0f}' if p.age else ''}, value {p.value})"


def draft_plan(
    pool: list[Prospect], setup: DraftSetup, taken: list[str] = (), mine: list[str] = (),
    rosters: dict[int, list[Prospect]] | None = None, sims: int = SIMS, seed: int = 7,
) -> dict:
    """`taken`/`mine` are player ids already drafted (by anyone / by you); `rosters` maps slot -> players (live drafts)."""
    if not pool:
        raise LookupError("no player values for this draft (rookie values appear after the real NFL draft)")
    by_id = {p.id: p for p in pool}
    rosters = {s: list(ps) for s, ps in (rosters or {}).items()}
    rosters.setdefault(setup.slot, [])
    rosters[setup.slot] += [by_id[i] for i in mine if i in by_id and by_id[i] not in rosters[setup.slot]]
    gone = set(taken) | set(mine)
    start = len(gone) + 1
    available, chosen, drafted_at = simulate(pool, setup, gone, rosters, start, sims, seed)
    avg_pick = {pid: sum(v) / len(v) for pid, v in drafted_at.items()}
    left = [p for p in pool if p.id not in gone]

    picks = []
    for rnd, overall in my_picks(setup):
        if overall < start or overall > setup.value_rounds * setup.teams:
            continue
        seen = available[overall]
        prob = lambda p: seen[p.id] / sims  # noqa: E731
        picks.append({
            "round": rnd,
            "overall": overall,
            "simulations_took": [f"{_fmt(by_id[pid])}: {n / sims:.0%}" for pid, n in chosen[overall].most_common(3)],
            "likely_available": [_fmt(p) for p in left if prob(p) >= 0.6][:6],
            "maybe_available": [f"{_fmt(p)}: {prob(p):.0%}" for p in left if 0.2 <= prob(p) < 0.6][:5],
        })

    next_picks = [o for _, o in my_picks(setup) if o >= start]
    position_tiers = {}
    for pos in CORE_POSITIONS:
        rows = []
        for i, tier in enumerate(tiers(left, pos), 1):
            gone_by = max((avg_pick.get(p.id, setup.rounds * setup.teams) for p in tier), default=0)
            yours = next((o for o in next_picks if o >= gone_by), None)
            rows.append({
                "tier": i,
                "players": [p.name for p in tier],
                "usually_gone_by_pick": round(gone_by),
                "last_pick_of_yours_before_it_runs_out": max((o for o in next_picks if o < gone_by), default=None),
                "first_pick_of_yours_after": yours,
            })
        position_tiers[pos] = rows

    repl = replacement_levels(left, setup)
    late = sorted({s for s in setup.lineup if s in LATE_ONLY})
    return {
        "report": "draft_plan",
        "setup": {
            "teams": setup.teams, "rounds": setup.rounds, "your_slot": setup.slot, "draft_type": setup.kind,
            "third_round_reversal": bool(setup.reversal_round), "lineup": list(setup.lineup),
            "superflex": setup.superflex, "ppr": setup.ppr, "league_type": "dynasty" if setup.dynasty else "redraft",
            "value_basis": "dynasty value" if setup.dynasty else "this-season value",
        },
        "on_the_clock_now": start in next_picks[:1],
        "current_pick": start,
        "your_roster_so_far": [_fmt(p) for p in rosters[setup.slot]],
        "best_available_now": [f"{_fmt(p)}, value over replacement {p.value - repl[p.position]}" for p in left[:8]],
        "your_picks": picks,
        "position_tiers": position_tiers,
        "replacement_value": repl,
        "late_round_positions": f"take {', '.join(late)} with your last {len(late)} pick(s)" if late else None,
        "simulations": sims,
    }
