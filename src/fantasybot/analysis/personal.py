"""Advice for one manager (you): lineup check, waiver targets, buy-low trade targets,
rival scouting and a watchlist. Pure functions over models and values."""

from __future__ import annotations

from ..models import Side
from ..values import ValueBook
from .dynasty import CORE_POSITIONS, TeamAssets
from .names import match
from .positions import can_fill

SIT = {"Out", "IR", "Doubtful", "Suspended", "PUP", "NA", "Inactive", "O", "D", "INJURY_RESERVE", "OUT", "DOUBTFUL", "SUSPENSION"}
MAX_BID_PCT = 30  # never suggest more than this share of your remaining FAAB on one player


def _worth(p, values: dict[str, int]) -> tuple[float | None, str]:
    """Projected points when the platform has them (ESPN), else this-season consensus value (None if unknown)."""
    if p.projected:
        return float(p.projected), "projected points"
    return (float(values[p.name]) if values.get(p.name) else None), "this-season value"


def _fits(starter, bench) -> bool:
    """Can the bench player take this starter's lineup spot?"""
    if starter.slot:
        return can_fill(starter.slot, bench.position)
    return starter.position == bench.position  # slot unknown: only like-for-like


def lineup_check(side: Side, starter_slots: int, values: dict[str, int]) -> dict:
    """Problems with your lineup for the coming week: empty spots, players who won't play, better bench options."""
    playing = lambda p: not p.bye and (p.injury_status or "") not in SIT  # noqa: E731
    starters = [p for p in side.lineup if p.starter]
    bench = [p for p in side.lineup if not p.starter and playing(p)]
    swaps, open_spots = [], list(starters)
    # Fill spots of starters who won't play first, then upgrades where both players have a known worth.
    for s in sorted(open_spots, key=lambda p: playing(p)):
        options = [b for b in bench if _fits(s, b)]
        if not options:
            continue
        b = max(options, key=lambda x: _worth(x, values)[0] or 0)
        b_worth, basis = _worth(b, values)
        s_worth = _worth(s, values)[0]
        if not playing(s) or (b_worth is not None and s_worth is not None and b_worth > s_worth * 1.1):
            reason = ("on bye" if s.bye else s.injury_status) if not playing(s) else f"{basis}: {b_worth:.1f} vs {s_worth:.1f}"
            swaps.append({"start": f"{b.name} ({b.position})", "instead_of": f"{s.name} ({s.slot or s.position})", "why": reason})
            bench.remove(b)
    return {
        "empty_starting_spots": max(starter_slots - len(starters), 0),
        "starters_not_playing": [f"{p.name} ({p.position}): {'bye week' if p.bye else p.injury_status}" for p in starters if not playing(p)],
        "questionable_starters": [f"{p.name} ({p.position})" for p in starters if (p.injury_status or "") in ("Questionable", "QUESTIONABLE", "Q")],
        "suggested_swaps": swaps,
    }


def suggested_bid(value: int, your_starter: int, faab_left: int | None) -> dict:
    """A FAAB bid from how much the player would upgrade your current starter at his position:
    about 10% of what you have left for a like-for-like player, up to 30% for a clear upgrade,
    a token bid for depth."""
    ratio = value / your_starter if your_starter else 1.5
    pct = int(min(MAX_BID_PCT, max(1, round(10 * ratio**2))))
    return {"vs_your_starter": f"{ratio:.0%}", "bid_pct_of_remaining": pct, **({"bid": max(1, faab_left * pct // 100)} if faab_left else {})}


def waiver_targets(
    book: ValueBook, rostered: set[str], needs: list[str], starter_value: dict[str, int],
    faab_left: int | None = None, trending: dict[str, int] | None = None, limit: int = 8,
) -> list[dict]:
    """The best unrostered players by consensus value, needs first, with how many Sleeper leagues are adding them.
    `starter_value` is the value of your current starter (the weakest one) at each position."""
    trending = trending or {}
    free = [(pid, v) for pid, v in book.players.items() if pid not in rostered and v.value > 0 and v.position in CORE_POSITIONS]
    free.sort(key=lambda x: -(x[1].value * (1.3 if x[1].position in needs else 1)))
    rows = []
    for pid, v in free[:limit]:
        row = {"player": f"{v.name} ({v.position}{f', {v.age:.0f}' if v.age else ''})", "value": v.value, "trend_30d": v.trend_30d,
               "fills_a_need": v.position in needs}
        if pid in trending:
            row["adds_across_sleeper_48h"] = trending[pid]
        if faab_left is not None:
            row.update(suggested_bid(v.value, starter_value.get(v.position, 0), faab_left))
        rows.append(row)
    return rows


def buy_low(assets: dict[str, TeamAssets], me: str, needs: list[str], sellers: set[str], limit: int = 6) -> list[dict]:
    """Players at your need positions whose value fell this month, on teams likely to sell."""
    rows = [
        (t, a) for tid, t in assets.items() if tid != me and tid in sellers
        for a in t.assets if not a.is_pick and a.trend_30d < 0 and (not needs or a.position in needs)
    ]
    rows.sort(key=lambda x: (x[1].trend_30d / max(x[1].value, 1), -x[1].value))
    return [
        {"player": f"{a.label} ({a.position}{f', {a.age:.0f}' if a.age else ''})", "team": t.name, "value": a.value, "trend_30d": a.trend_30d}
        for t, a in sorted(rows[: limit * 2], key=lambda x: -x[1].value)[:limit]
    ]


def scouting(rows: list[dict], me: str, sellers: set[str]) -> list[dict]:
    """Every rival's needs and surplus, and how well they match yours as a trade partner."""
    mine = next(r for r in rows if r["team"] == me)
    out = []
    for r in rows:
        if r["team"] == me:
            continue
        they_have = sorted(set(r["strengths"]) & set(mine["needs"]))
        they_need = sorted(set(r["needs"]) & set(mine["strengths"]))
        out.append({
            "team": r["team"],
            "needs": r["needs"],
            "strengths": r["strengths"],
            "mode": "seller" if r["team"] in sellers else "buyer",
            "they_have_what_you_need": they_have,
            "they_need_what_you_have": they_need,
            "trade_fit": len(they_have) + len(they_need),
            **({"window": r["window"]} if "window" in r else {}),
        })
    return sorted(out, key=lambda x: -x["trade_fit"])


def watchlist(book: ValueBook, names: list[str], owners: dict[str, str]) -> list[dict]:
    """Each watched player's value, trend and who has him (owners: player id -> team name)."""
    players = list(book.players.items())
    out = []
    for q in names:
        hits = match(q, players, lambda x: x[1].name)
        if not hits:
            out.append({"player": q, "status": "no consensus value found"})
            continue
        pid, v = max(hits, key=lambda x: x[1].value)
        out.append({"player": f"{v.name} ({v.position})", "value": v.value, "trend_30d": v.trend_30d, "team": owners.get(pid, "free agent")})
    return out
