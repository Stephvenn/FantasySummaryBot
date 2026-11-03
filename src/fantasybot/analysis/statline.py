"""The absurd stat line a losing team's last player would have needed to win the game.

For large losses, work out what a starter (a defense or kicker if the loser had one) would have had to do to cover the whole gap, as a
made-up stat line scored standard plus the league's points per reception. Only stat lines that are truly absurd are kept. The numbers
are arithmetic, not real plays."""

from __future__ import annotations

from math import ceil

from ..models import Matchup, PlayerLine, Team
from .positions import ALIASES

MIN_MARGIN = 12.0  # a near miss isn't funny; the loss has to be by a real gap
RIDICULOUS = {"QB": 45.0, "RB": 40.0, "WR": 40.0, "TE": 40.0, "K": 20.0, "DEF": 25.0}  # fewer points than this is a plausible big game
FUNNIEST = ("DEF", "K")  # asking a defense or kicker to cover the gap is the best version of the joke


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


def last_player_needs(games: list[Matchup], teams: dict[str, Team], ppr: float, limit: int = 2) -> list[dict]:
    """Large losses where the stat line needed to cover the gap is absurd. Each loser's defense or kicker is the victim when it has one,
    else its lowest-scoring starter. Most absurd first."""
    out = []
    for m in games:
        loser, winner = m.loser_side(), m.winner_side()
        if not (m.away and m.started and loser and winner) or m.margin < MIN_MARGIN:
            continue
        starters = [p for p in loser.lineup if p.starter and p.position and not p.bye]
        if not starters:
            continue
        p: PlayerLine = min(starters, key=lambda x: (ALIASES.get(x.position, x.position) not in FUNNIEST, x.points))
        pos = ALIASES.get(p.position, p.position)
        target = p.points + m.margin + 0.1  # one tenth past a tie
        line = needed_line(p.position, target, ppr)
        if not line or target < RIDICULOUS.get(pos, 1e9):
            continue
        out.append({
            "team": teams[loser.team_id].name, "lost_to": teams[winner.team_id].name, "lost_by": round(m.margin, 2),
            "last_player": f"{p.name} ({pos})", "scored": round(p.points, 1),
            "needed_points": round(target, 1), "needed_stat_line": line,
            "_absurdity": target / RIDICULOUS[pos] * (1.5 if pos in FUNNIEST else 1.0),
        })
    out.sort(key=lambda r: -r["_absurdity"])
    for r in out:
        del r["_absurdity"]
    return out[:limit]
