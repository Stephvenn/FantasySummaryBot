"""Pending trades, applied hypothetically: an accepted trade still in review is as good as done, so rosters,
strength and the coming week's projections are worked out as if it had already gone through."""

from __future__ import annotations

from copy import deepcopy

from ..models import Matchup, PlayerLine, Side, Transaction
from .positions import ALIASES, SLOT_ELIGIBLE, can_fill


def pending_trades(txs: list[Transaction]) -> list[Transaction]:
    return [t for t in txs if t.kind == "trade" and t.pending]


def _best_starters(players: list[PlayerLine], slots: list[str]) -> list[PlayerLine]:
    """Greedy best lineup by projected points, tightest slots first (the same method the lineup analysis uses)."""
    pool = sorted((p for p in players if p.position), key=lambda p: -(p.projected or 0.0))
    chosen = []
    for slot in sorted(slots, key=lambda s: len(SLOT_ELIGIBLE[s])):
        pick = next((p for p in pool if can_fill(slot, p.position)), None)
        if pick:
            pool.remove(pick)
            pick.slot = slot
            chosen.append(pick)
    return chosen


def apply_pending_trades(sides: list[Side], txs: list[Transaction], reproject: bool = False) -> list[Side]:
    """Copies of `sides` with every pending trade's players moved to their new team. With `reproject`, each team that got
    someone also re-picks its starters by projected points (a traded player starts only if projected above the player he
    replaces) and its team projection moves by the difference. Sides untouched by a trade come back as they were."""
    trades = pending_trades(txs)
    if not trades:
        return sides
    out = {s.team_id: deepcopy(s) for s in sides}
    touched: set[str] = set()
    for t in trades:
        for name, new_team in t.adds:
            old = next((tid for tid, s in out.items() if tid != new_team and any(p.name == name for p in s.lineup)), None)
            if old is None or new_team not in out:
                continue  # a player or team outside this week's sides (e.g. a bye): nothing to move
            player = next(p for p in out[old].lineup if p.name == name)
            out[old].lineup.remove(player)
            player.starter, player.slot = False, ""
            out[new_team].lineup.append(player)
            touched |= {old, new_team}
    if reproject:
        for tid in touched:
            side = out[tid]
            original = next(s for s in sides if s.team_id == tid)  # the slots to fill are the ones the team started with
            slots = [ALIASES.get(p.slot, p.slot) for p in original.lineup if p.starter]
            if not slots or any(s not in SLOT_ELIGIBLE for s in slots):
                continue
            before = sum(p.projected or 0.0 for p in original.lineup if p.starter)
            for p in side.lineup:
                p.starter, p.slot = False, ""
            for p in _best_starters(side.lineup, slots):
                p.starter = True
            after = sum(p.projected or 0.0 for p in side.lineup if p.starter)
            if side.projected is not None:
                side.projected = round(side.projected + after - before, 2)
    return [out[s.team_id] for s in sides]


def apply_to_matchups(games: list[Matchup], txs: list[Transaction]) -> list[Matchup]:
    """The same overlay for whole matchups. The caller decides which weeks to use it on: never a finished week,
    whose scores are history, but the current week even if some games have started."""
    if not pending_trades(txs):
        return games
    # all the week's teams at once: the two sides of a trade are usually in different matchups
    moved = {s.team_id: s for s in apply_pending_trades([s for m in games for s in m.sides], txs, reproject=True)}
    return [Matchup(week=m.week, home=moved[m.home.team_id], away=moved[m.away.team_id] if m.away else None,
                    is_playoff=m.is_playoff, final=m.final) for m in games]
