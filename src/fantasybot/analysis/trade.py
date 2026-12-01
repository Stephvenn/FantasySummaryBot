"""Trade evaluation and trade ideas, built on the dynasty outlook (analysis/dynasty.py).

Fairness uses consensus values with a "consolidation" adjustment: in a 2-for-1 the
side getting the single best player usually wins, so each extra piece in a package
counts for less (100%, 80%, 65%, then 50%). In redraft leagues this-season values
are used instead of dynasty values, and only this-season strength matters.
"""

from __future__ import annotations

from dataclasses import replace
from itertools import combinations

from .dynasty import Asset, TeamAssets, outlook
from .names import match, norm, player_key
from .positions import CORE_POSITIONS

PACKAGE_WEIGHTS = (1.0, 0.8, 0.65)
EXTRA_WEIGHT = 0.5
FAIR = 0.08  # within 8% = fair
MIN_PLAY_VALUE = 300  # value plays only involve assets worth at least this in both sources
WIN_NOW_WINDOWS = ("🏆 Juggernaut", "💪 Contender", "⏳ Window closing")
DYNASTY_FIELDS = ("future_rank", "win_now_rank", "future_score", "win_now_score", "avg_age", "window", "needs", "strengths")
REDRAFT_FIELDS = ("win_now_rank", "win_now_score", "needs", "strengths")


def find_team(assets: dict[str, TeamAssets], query: str) -> TeamAssets:
    teams = list(assets.values())
    exact = [t for t in teams if norm(query) in (norm(t.name), norm(t.owner))]
    hits = exact or match(query, teams, lambda t: f"{t.name} {t.owner}", initials=False)
    if len(hits) != 1:
        found = "several teams" if hits else "no team"
        raise LookupError(f"{found} matching {query!r}; teams: {', '.join(t.name for t in teams)}")
    return hits[0]


def find_asset(team: TeamAssets, query: str) -> Asset:
    """Match a player or pick on a team by (partial or fuzzy) name, e.g. "jsn", "2027 1st"."""
    hits = match(query, team.assets, lambda a: a.label)
    if not hits:
        raise LookupError(f"{team.name} has no player or pick matching {query!r}")
    return max(hits, key=lambda a: a.value)  # e.g. "2027 1st" with two of them: the better one


def package_value(assets: list[Asset], dynasty: bool = True) -> float:
    vals = sorted((a.value if dynasty else a.redraft for a in assets), reverse=True)
    weights = list(PACKAGE_WEIGHTS) + [EXTRA_WEIGHT] * max(0, len(vals) - len(PACKAGE_WEIGHTS))
    return sum(v * w for v, w in zip(vals, weights))


def lineup_strength(assets: list[Asset], starter_slots: int) -> float:
    """Rough weekly-points proxy for a team's best lineup. Trade values grow much faster than
    points (a star is worth ~5x a solid starter but doesn't score 5x), so each player counts
    by the square root of his this-season value."""
    return sum(sorted((a.redraft ** 0.5 for a in assets if not a.is_pick), reverse=True)[:starter_slots])


def _apply(assets: dict[str, TeamAssets], a: str, give: list[Asset], b: str, get: list[Asset]) -> dict[str, TeamAssets]:
    moved = dict(assets)
    moved[a] = replace(assets[a], assets=sorted([x for x in assets[a].assets if x not in give] + get, key=lambda x: -x.value))
    moved[b] = replace(assets[b], assets=sorted([x for x in assets[b].assets if x not in get] + give, key=lambda x: -x.value))
    return moved


def _describe(a: Asset, dynasty: bool) -> str:
    worth = f"value {a.value}, this-season {a.redraft}" if dynasty else f"value {a.redraft}"
    return f"{a.label} ({a.position}{f', {a.age:.0f}' if a.age else ''}) {worth}"


def _side(name: str, sends: list[Asset], receives: list[Asset], before: dict, after: dict, dynasty: bool) -> dict:
    fields = DYNASTY_FIELDS if dynasty else REDRAFT_FIELDS
    return {
        "team": name,
        "sends": [_describe(a, dynasty) for a in sends],
        "receives": [_describe(a, dynasty) for a in receives],
        "package_value_in": round(package_value(receives, dynasty)),
        "package_value_out": round(package_value(sends, dynasty)),
        "this_season_value_change": sum(a.redraft for a in receives) - sum(a.redraft for a in sends),
        "before": {k: before.get(k) for k in fields},
        "after": {k: after.get(k) for k in fields},
    }


def evaluate_trade(
    assets: dict[str, TeamAssets], team_a: str, give: list[str], team_b: str, get: list[str], starter_slots: int, dynasty: bool = True
) -> dict:
    a, b = find_team(assets, team_a), find_team(assets, team_b)
    if a.team_id == b.team_id:
        raise LookupError("both sides of the trade are the same team")
    gives = [find_asset(a, q) for q in give]
    gets = [find_asset(b, q) for q in get]
    moved = _apply(assets, a.team_id, gives, b.team_id, gets)
    before = {r["team"]: r for r in outlook(assets, starter_slots)}
    after = {r["team"]: r for r in outlook(moved, starter_slots)}
    strength = {t.team_id: lineup_strength(moved[t.team_id].assets, starter_slots) / (lineup_strength(t.assets, starter_slots) or 1) for t in (a, b)}
    out_a, in_a = package_value(gives, dynasty), package_value(gets, dynasty)
    edge = (in_a - out_a) / max(in_a, out_a, 1)
    if abs(edge) <= FAIR:
        verdict = "fair"
    else:
        winner = a.name if edge > 0 else b.name
        verdict = f"{'clearly ' if abs(edge) > 0.2 else ''}favors {winner}"
    return {
        "you": a.name,
        "partner": b.name,
        "value_basis": "dynasty value" if dynasty else "this-season value",
        "fairness": {"verdict": verdict, "your_edge": f"{edge:+.0%}"},
        "your_side": _side(a.name, gives, gets, before[a.name], after[a.name], dynasty),
        "their_side": _side(b.name, gets, gives, before[b.name], after[b.name], dynasty),
        # The only assets a counter-offer may use: each team's most valuable players and picks.
        "_strength_change": strength,  # team id -> lineup strength after / before (for playoff odds; not shown)
        "counter_material": {t.name: [f"{x.label} ({x.position}, {x.value})" for x in t.assets[:12] if x.value] for t in (a, b)},
    }


def value_plays(
    market: dict[str, TeamAssets], model: dict[str, TeamAssets], me: str, dynasty: bool = True, limit: int = 8,
    their_floor: float = -0.03, their_cap: float = 0.30, my_gain: float = 0.15,
) -> list[dict]:
    """Trades the other manager should accept at market prices (from even to generous for them)
    that our model says help you: where the two value sources disagree, the market is the price
    and the model is the judgement. One idea per target player."""
    mine = find_team(market, me)
    twin = {(tid, player_key(a.label)): a for tid, t in model.items() for a in t.assets}
    pair = lambda tid, a: (a, twin.get((tid, player_key(a.label))))  # noqa: E731
    worth = (lambda a: a.value) if dynasty else (lambda a: a.redraft)  # noqa: E731
    floor = MIN_PLAY_VALUE
    # Both sides need real value in both sources: giving away a player the model rates at zero
    # (out for the season, say) looks like a free win but is just a rounding artefact.
    my_assets = [p for a in mine.assets[:14] if (p := pair(mine.team_id, a))[1] and worth(a) >= floor and worth(p[1]) >= floor]
    ideas = []
    for tid, team in market.items():
        if tid == mine.team_id:
            continue
        for target in [p for a in team.assets[:12] if (p := pair(tid, a))[1] and worth(a) >= floor and worth(p[1]) >= floor]:
            for n in (1, 2):
                for give in combinations(my_assets, n):
                    mk_out, mk_in = package_value([g[0] for g in give], dynasty), package_value([target[0]], dynasty)
                    mo_out, mo_in = package_value([g[1] for g in give], dynasty), package_value([target[1]], dynasty)
                    theirs = (mk_out - mk_in) / max(mk_in, mk_out, 1)
                    yours = (mo_in - mo_out) / max(mo_in, mo_out, 1)
                    if their_floor <= theirs <= their_cap and yours >= my_gain:
                        ideas.append({"partner": team.name, "you_give": [g[0].label for g in give], "you_get": [target[0].label],
                                      "their_edge_at_market": f"{theirs:+.0%}", "your_edge_by_model": f"{yours:+.0%}",
                                      "_score": mo_in - mo_out})  # rank by the value you actually gain
    ideas.sort(key=lambda i: -i["_score"])
    seen, out = set(), []
    for i in ideas:
        if i["you_get"][0] not in seen:
            seen.add(i["you_get"][0])
            out.append({k: v for k, v in i.items() if k != "_score"})
        if len(out) >= limit:
            break
    return out


def suggest_trades(
    assets: dict[str, TeamAssets], me: str, starter_slots: int, partner: str | None = None, limit: int = 5, dynasty: bool = True
) -> list[dict]:
    """Fair-value trades that fill my needs from teams with a surplus there (and vice versa)."""
    mine = find_team(assets, me)
    rows = {r["team"]: r for r in outlook(assets, starter_slots)}
    my_row = rows[mine.name]
    win_now = not dynasty or my_row["window"] in WIN_NOW_WINDOWS
    partners = [find_team(assets, partner)] if partner else [t for t in assets.values() if t.team_id != mine.team_id]
    key = (lambda a: a.value) if dynasty else (lambda a: a.redraft)
    gain = (lambda got, gave: sum(a.redraft for a in got) - sum(a.redraft for a in gave)) if win_now else (
        lambda got, gave: sum(a.value for a in got) - sum(a.value for a in gave) + 300 * sum(1 for a in got if a.age and a.age <= 24)
    )
    ideas = []
    for them in partners:
        their_row = rows[them.name]
        want_pos = set(my_row["needs"]) or set(CORE_POSITIONS)
        give_pos = set(their_row["needs"]) | set(my_row["strengths"]) or {*CORE_POSITIONS, "PICK"}
        targets = [a for a in them.assets if a.position in want_pos and key(a) > 0][:8]
        offers = [a for a in mine.assets if (a.position in give_pos or a.is_pick) and key(a) > 0][:10]
        for t in targets:
            for n in (1, 2):
                for combo in combinations(offers, n):
                    out_v, in_v = package_value(list(combo), dynasty), package_value([t], dynasty)
                    edge = (in_v - out_v) / max(in_v, out_v, 1)
                    if abs(edge) <= FAIR:
                        ideas.append({
                            "partner": them.name,
                            "you_give": [a.label for a in combo],
                            "you_get": [t.label],
                            "edge_for_you": f"{edge:+.0%}",
                            "why": f"you need {t.position}" + (f"; they need {', '.join(sorted(set(their_row['needs']) & {a.position for a in combo}))}" if set(their_row["needs"]) & {a.position for a in combo} else ""),
                            "_score": gain([t], list(combo)),
                        })
    ideas.sort(key=lambda i: -i["_score"])
    seen, out = set(), []
    for i in ideas:  # one idea per target player keeps the list varied
        if i["you_get"][0] in seen:
            continue
        seen.add(i["you_get"][0])
        out.append({k: v for k, v in i.items() if k != "_score"})
        if len(out) >= limit:
            break
    return out
