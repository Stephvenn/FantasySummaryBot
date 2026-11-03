"""The absurd stat line a losing team's last player would have needed to win the game.

For large losses, work out what a starter would have had to do to cover the whole gap, as a
made-up stat line scored standard plus the league's points per reception. Only stat lines that are truly absurd are kept. The numbers
are arithmetic, not real plays."""

from __future__ import annotations

from math import ceil

from ..models import Matchup, PlayerLine, Team
from .positions import ALIASES

MIN_MARGIN = 12.0  # a near miss isn't funny; the loss has to be by a real gap
RIDICULOUS = {"QB": 45.0, "RB": 40.0, "WR": 40.0, "TE": 40.0, "K": 30.0, "DEF": 25.0}  # fewer points than this is a plausible big game
PREFERRED = ("DEF", "WR", "RB", "TE", "QB", "K")  # the order victims are picked in; a kicker is the last resort so it doesn't become the whole bit


def needed_line(position: str, target: float, ppr: float) -> str | None:
    """A stat line worth `target` fantasy points, e.g. '3 touchdowns, 9 catches and 140 yards'. None for positions we can't phrase."""
    pos = ALIASES.get(position, position)
    if target <= 0:
        return None
    if pos in ("RB", "WR", "TE"):
        tds = max(1, round(0.5 * target / 6))
        catches = round(0.2 * target / ppr) if ppr > 0 else 0
        yards = max(0, round((target - tds * 6 - catches * ppr) / 0.1))
        parts = [f"{tds} touchdown{'s' * (tds != 1)}"]
        if catches:
            parts.append(f"{catches} catch{'es' * (catches != 1) or ''}")
        parts.append(f"{yards} total yards")
        return ", ".join(parts[:-1]) + f" and {parts[-1]}" if len(parts) > 1 else parts[0]
    if pos == "QB":
        tds = max(1, round(0.5 * target / 4))
        yards = max(0, round((target - tds * 4) / 0.04))
        return f"{tds} touchdown pass{'es' * (tds != 1) or ''} and {yards} passing yards"
    if pos == "K":
        n = ceil(target / 3)
        return f"{n} field goal{'s' * (n != 1)}"
    if pos == "DEF":
        n = ceil(target / 6)
        return f"{n} defensive touchdown{'s' * (n != 1)}"
    return None


def last_player_needs(games: list[Matchup], teams: dict[str, Team], ppr: float, limit: int = 3) -> list[dict]:
    """Large losses where the stat line needed to cover the gap is absurd, biggest gaps first. Each loser offers its lowest-scoring starter
    at each position; up to three games are highlighted, each with a different position, and a kicker is only picked when nothing else fits."""
    options = []
    for m in sorted(games, key=lambda g: -g.margin):
        loser, winner = m.loser_side(), m.winner_side()
        if not (m.away and m.started and loser and winner) or m.margin < MIN_MARGIN:
            continue
        lowest: dict[str, PlayerLine] = {}
        for p in loser.lineup:
            pos = ALIASES.get(p.position, p.position)
            if p.starter and pos in RIDICULOUS and not p.bye and (pos not in lowest or p.points < lowest[pos].points):
                lowest[pos] = p
        found = []
        for pos, p in lowest.items():
            target = p.points + m.margin + 0.1  # one tenth past a tie
            line = needed_line(pos, target, ppr)
            if line and target >= RIDICULOUS[pos]:
                found.append((pos, {
                    "team": teams[loser.team_id].name, "lost_to": teams[winner.team_id].name, "lost_by": round(m.margin, 2),
                    "last_player": f"{p.name} ({pos})", "scored": round(p.points, 1), "needed_points": round(target, 1), "needed_stat_line": line,
                }))
        if found:
            options.append(sorted(found, key=lambda f: PREFERRED.index(f[0])))
    out, used = [], set()
    for found in options:
        pos, row = next(((p, r) for p, r in found if p not in used), (None, None))
        if pos:  # a game with only a position that's already been used is skipped, so no two highlights repeat one
            used.add(pos)
            out.append(row)
    return out[:limit]
