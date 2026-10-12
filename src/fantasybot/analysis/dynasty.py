"""Dynasty outlook: how good each roster is now, how good it's set up to be, and why.

Built on consensus values (values.py). Shared by the monthly Dynasty Outlook post,
the dynasty note in recaps, and the trade evaluator (analysis/trade.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import mean

from ..models import FuturePick, RosterPlayer, Team
from ..values import PlayerValue, ValueBook, ordinal

# Age where a position's value typically starts falling off.
AGE_CLIFF = {"QB": 34, "RB": 27, "WR": 30, "TE": 30}
YOUNG = 24
# Yearly value change once a player is past his position's prime (from AGE_CLIFF), and for
# young players still developing. A rough, typical curve: real careers vary a lot.
DECLINE = {"QB": 0.10, "RB": 0.25, "WR": 0.15, "TE": 0.15}
GROWTH = 0.05
HORIZON = 3
DEPTH = 5  # beyond the starting lineup, how many bench players count toward a team's future
CORE_POSITIONS = ("QB", "RB", "WR", "TE")


@dataclass
class Asset:
    """A player or a draft pick, valued."""

    label: str
    value: int
    redraft: int = 0
    position: str = "PICK"
    age: float | None = None
    trend_30d: int = 0

    @property
    def is_pick(self) -> bool:
        return self.position == "PICK"


@dataclass
class TeamAssets:
    team_id: str
    name: str
    owner: str = ""
    assets: list[Asset] = field(default_factory=list)


def pick_tier(original_rank: int | None, n_teams: int) -> str | None:
    """Next year's pick: a bad team's pick lands early. Rank 1 = best record."""
    if not original_rank:
        return None
    third = n_teams / 3
    return "Late" if original_rank <= third else "Early" if original_rank > 2 * third else "Mid"


def pick_label(pick: FuturePick, tier: str | None, teams: dict[str, Team], holder: str) -> str:
    own = "" if pick.original_team_id == holder else f" (from {teams[pick.original_team_id].name})" if pick.original_team_id in teams else ""
    return f"{pick.season} {ordinal(pick.round)}{f' ({tier})' if tier else ''}{own}"


def build_assets(
    teams: dict[str, Team],
    rosters: dict[str, list[RosterPlayer]],
    picks: dict[str, list[FuturePick]],
    book: ValueBook,
    standing_rank: dict[str, int],
    next_draft: int,
) -> dict[str, TeamAssets]:
    out = {}
    for tid, team in teams.items():
        assets = []
        for rp in rosters.get(tid, []):
            v: PlayerValue = book.player(rp)
            assets.append(Asset(label=v.name or rp.name, value=v.value, redraft=v.redraft, position=v.position or rp.position, age=v.age or rp.age, trend_30d=v.trend_30d))
        for pk in picks.get(tid, []):
            tier = pick_tier(standing_rank.get(pk.original_team_id), len(teams)) if pk.season == next_draft else None
            assets.append(Asset(label=pick_label(pk, tier, teams, tid), value=book.pick(pk, tier)))
        assets.sort(key=lambda a: -a.value)
        out[tid] = TeamAssets(team_id=tid, name=team.name, owner=team.owner, assets=assets)
    return out


def aged_value(a: Asset, years: int) -> float:
    """What a player's value would be in `years` on a typical age curve (picks keep their value)."""
    if a.is_pick or not a.age:
        return float(a.value)
    v, age = float(a.value), a.age
    for _ in range(years):
        age += 1
        if age > AGE_CLIFF.get(a.position, 99):
            v *= 1 - DECLINE.get(a.position, 0.15)
        elif age <= YOUNG:
            v *= 1 + GROWTH
    return v


def core_value(assets: list[Asset], starter_slots: int, value=lambda a: a.value) -> float:
    """The players who matter (lineup + a few depth pieces) plus picks, not deep bench filler."""
    players = sorted((value(a) for a in assets if not a.is_pick), reverse=True)
    return sum(players[: starter_slots + DEPTH]) + sum(value(a) for a in assets if a.is_pick)


def team_metrics(t: TeamAssets, starter_slots: int) -> dict:
    players = [a for a in t.assets if not a.is_pick]
    picks = [a for a in t.assets if a.is_pick]
    aged = [a for a in players if a.age and a.value]
    by_pos = {pos: sum(a.value for a in players if a.position == pos) for pos in CORE_POSITIONS}
    young = sorted((a for a in players if a.age and a.age <= YOUNG - 1), key=lambda a: -a.value)
    return {
        "team": t.name,
        "owner": t.owner,
        "player_value": sum(a.value for a in players),
        "pick_value": sum(a.value for a in picks),
        "future_value": core_value(t.assets, starter_slots),
        f"value_in_{HORIZON}_years": round(core_value(t.assets, starter_slots, lambda a: aged_value(a, HORIZON))),
        "win_now_value": sum(sorted((a.redraft for a in players), reverse=True)[:starter_slots]),
        "avg_age": round(sum(a.age * a.value for a in aged) / sum(a.value for a in aged), 1) if aged else None,
        "young_value": sum(a.value for a in players if a.age and a.age <= YOUNG),
        "aging_value": sum(a.value for a in players if a.age and a.age >= AGE_CLIFF.get(a.position, 99)),
        "value_trend_30d": sum(a.trend_30d for a in players),
        "position_value": by_pos,
        "top_assets": [f"{a.label} ({a.position}, {a.value})" for a in t.assets[:4]],
        "best_young_player": f"{young[0].label} ({young[0].position}, age {young[0].age:.0f})" if young else None,
        "picks": [f"{a.label}: {a.value}" for a in picks if a.value],
    }


def _label(fut: int, now: int, aging_share: float, n: int) -> str:
    third, half = n / 3, n / 2
    if fut <= third and now <= third:
        return "🏆 Juggernaut"
    if now <= half and (aging_share >= 0.3 or fut - now >= third):
        return "⏳ Window closing"
    if now <= half:
        return "💪 Contender"
    if fut <= half:
        return "📈 Rising"
    if fut > 2 * third and now > 2 * third:
        return "🔨 Rebuild"
    return "😐 Stuck in the middle"


def outlook(assets: dict[str, TeamAssets], starter_slots: int) -> list[dict]:
    """Every team's metrics plus future/win-now ranks, 0-100 scores and a window label, best future first."""
    rows = [team_metrics(t, starter_slots) for t in assets.values()]
    if not rows:
        return []
    best_future = max(r["future_value"] for r in rows) or 1
    best_now = max(r["win_now_value"] for r in rows) or 1
    league_pos = {pos: mean(r["position_value"][pos] for r in rows) for pos in CORE_POSITIONS}
    for r in rows:
        r[f"change_in_{HORIZON}_years_pct"] = round(100 * (r[f"value_in_{HORIZON}_years"] / r["future_value"] - 1)) if r["future_value"] else 0
    for key, rank_key in (("future_value", "future_rank"), ("win_now_value", "win_now_rank"), (f"value_in_{HORIZON}_years", f"rank_in_{HORIZON}_years")):
        for i, r in enumerate(sorted(rows, key=lambda r: -r[key]), 1):
            r[rank_key] = i
    for r in rows:
        r["future_score"] = round(100 * r["future_value"] / best_future)
        r["win_now_score"] = round(100 * r["win_now_value"] / best_now)
        aging_share = r["aging_value"] / r["player_value"] if r["player_value"] else 0
        r["aging_share_pct"] = round(100 * aging_share)
        r["window"] = _label(r["future_rank"], r["win_now_rank"], aging_share, len(rows))
        rel = {pos: r["position_value"][pos] / league_pos[pos] if league_pos[pos] else 1 for pos in CORE_POSITIONS}
        r["strengths"] = [pos for pos, x in rel.items() if x >= 1.25]
        r["needs"] = [pos for pos, x in rel.items() if x <= 0.75]
    return sorted(rows, key=lambda r: r["future_rank"])


def league_notes(assets: dict[str, TeamAssets], top: int = 6) -> dict:
    """League-wide talking points: top young players, biggest risers and fallers, pick hoarders."""
    owned = [(t.name, a) for t in assets.values() for a in t.assets if not a.is_pick]
    fmt = lambda name, a: f"{a.label} ({a.position}{f', {a.age:.0f}' if a.age else ''}) - {name}"  # noqa: E731
    young = sorted((x for x in owned if x[1].age and x[1].age <= YOUNG - 1), key=lambda x: -x[1].value)
    by_trend = sorted((x for x in owned if x[1].trend_30d), key=lambda x: -x[1].trend_30d)
    hoarders = sorted(assets.values(), key=lambda t: -sum(a.value for a in t.assets if a.is_pick))
    return {
        "top_young_players": [fmt(n, a) + f", value {a.value}" for n, a in young[:top]],
        "value_risers_30d": [fmt(n, a) + f", +{a.trend_30d}" for n, a in by_trend[:top] if a.trend_30d > 0],
        "value_fallers_30d": [fmt(n, a) + f", {a.trend_30d}" for n, a in by_trend[::-1][:top] if a.trend_30d < 0],
        "most_draft_capital": [f"{t.name}: {sum(a.value for a in t.assets if a.is_pick)}" for t in hoarders[:3]],
    }
