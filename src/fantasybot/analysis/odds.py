"""Fair betting odds (no bookmaker's cut) from win chances: each game's moneylines, spread and total, and the futures in the bracket tables."""

from __future__ import annotations

import math
from statistics import NormalDist

LONGEST = 9900


def pct_value(pct: float) -> float:
    """A percentage to one decimal from 10% up, two below."""
    return round(pct, 1) if pct >= 10 else round(pct, 2)


def pct_text(pct: float) -> str:
    return f"{pct_value(pct):.1f}%" if pct >= 10 else f"{pct_value(pct):.2f}%"


def american(pct: float) -> str:
    """American odds for a chance in percent, capped at +/-9900."""
    p = min(max(pct / 100, 100 / (LONGEST + 100)), 1 - 100 / (LONGEST + 100))
    line = -100 * p / (1 - p) if p > 0.5 else 100 * (1 - p) / p
    return f"{round(line):+d}"


def _half(x: float) -> float:
    return math.floor(x * 2 + 0.5) / 2


def game_odds(home: dict, away: dict, sd: float) -> dict | None:
    """Moneylines, spread and over/under from the two projections and the league's week-to-week spread of scores."""
    hp, ap = home.get("projected"), away.get("projected")
    if hp is None or ap is None or sd <= 0:
        return None
    h, a = home["team"].strip(), away["team"].strip()
    home_pct = 100 * NormalDist().cdf((hp - ap) / (sd * math.sqrt(2)))
    spread = _half(abs(hp - ap))
    return {
        "favorite": h if hp >= ap else a,
        "spread": spread if spread else "pick'em",
        "over_under": _half(hp + ap),
        "win_pct": {h: pct_text(home_pct), a: pct_text(100 - home_pct)},
        "moneyline": {h: american(home_pct), a: american(100 - home_pct)},
    }
