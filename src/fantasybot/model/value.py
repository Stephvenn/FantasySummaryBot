"""Turn the model's projections into player and draft-pick values for one league's settings,
in the same shape as FantasyCalc's (values.ValueBook), so every tool can use either.

- This season (redraft) value: expected rest-of-season points above replacement, where
  replacement is the best player at the position you could realistically pick up: the next one
  after the players teams typically roster there, given the league's starting lineup and bench
  size (in superflex, teams stash quarterbacks, so the free one is far worse). "Expected" counts the
  uncertainty: a player projected near replacement still has a real chance of finishing well
  above it, and you keep that upside (if he busts, you start someone else), so his value is
  the average of max(0, points - replacement) over the range of outcomes, not just of his mean.
- Dynasty value: this season's plus the next few seasons' points above replacement, each
  season aged on a curve fitted from real careers and discounted for uncertainty.
- Rookie draft picks: what the model expects from the rookie taken at that spot, using this
  year's rookie class as the template. No market data anywhere.
Both scales put the league's most valuable player at 10,000.
"""

from __future__ import annotations

import math
from collections import defaultdict

from ..analysis.positions import SLOT_ELIGIBLE
from ..models import LeagueInfo
from ..net import DiskCache
from ..values import PlayerValue, ValueBook, ordinal
from .data import week1_rosters
from .features import season_games
from .project import HISTORY_FROM, current_season, projections, season_data

SCALE = 10_000
YEARS = 4  # future seasons counted in dynasty value
DISCOUNT = 0.75  # each later season counts this much less: rosters, roles and the model's foresight all fade
# Projection uncertainty, from the backtest: points-per-game misses average about 2.6, i.e. a
# standard deviation of about 3.3 (x1.25 for normal errors); games played is uncertain by about
# 30% of a season; and each season further out is less certain still.
PPG_SD = 3.3
GAMES_SD = 0.3
YEAR_SD_GROWTH = 0.35
MIN_PAIRS = 30
PICK_ROUNDS = 5
TIER_POSITION = {"Early": 1 / 6, "Mid": 1 / 2, "Late": 5 / 6}  # where in the round a tiered pick lands
DEFAULT_LINEUP = ("QB", "RB", "RB", "WR", "WR", "TE", "FLEX")


def age_curves(rec: float, cache: DiskCache, last: int) -> dict[str, dict[int, float]]:
    """How a player's points change with one more year of age, by position, from every career since
    2010: next season's points over this season's at each age, divided by the same ratio for all
    ages at the position. Dividing removes regression to the mean (good seasons are followed by
    ordinary ones at any age), which the projection already accounts for, leaving the aging effect.
    Players who didn't play the next season count as zero, so retirement and lost jobs are part of
    it. Neighbouring ages are pooled (3-year window) to smooth noise."""
    data, rosters = season_data(range(HISTORY_FROM, last + 1), rec, cache)
    sums: dict[str, dict[int, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0]))  # next, this, pairs
    for s in range(HISTORY_FROM, last):
        for pid, ln in data[s].lines.items():
            info = rosters[s].get(pid) or {}
            birth = info.get("birth") or ""
            if ln.games < 6 or ln.pos not in ("QB", "RB", "WR", "TE") or len(birth) < 4:
                continue
            age = s - int(birth[:4])
            nxt = data[s + 1].lines.get(pid)
            this_rate = ln.pts / ln.games * season_games(s)
            next_rate = nxt.pts / season_games(s + 1) * season_games(s) if nxt else 0.0
            for a in (age - 1, age, age + 1):
                pair = sums[ln.pos][a]
                pair[0] += next_rate
                pair[1] += this_rate
                pair[2] += 1
    curves: dict[str, dict[int, float]] = {}
    for pos, by_age in sums.items():
        ok = {a: (n, d) for a, (n, d, count) in by_age.items() if d and count >= MIN_PAIRS}
        overall = sum(n for n, _ in ok.values()) / (sum(d for _, d in ok.values()) or 1)
        curves[pos] = {a: min(1.25, max(0.4, n / d / overall)) for a, (n, d) in ok.items()}
    return curves


def _curve(curves: dict, pos: str, age: float | None) -> float:
    pos_curve = curves.get(pos) or {}
    if not age or not pos_curve:
        return 1.0
    a = int(age)
    if a in pos_curve:
        return pos_curve[a]
    nearest = min(pos_curve, key=lambda k: abs(k - a))
    return pos_curve[nearest]


def replacement(players: list[dict], key: str, info: LeagueInfo, teams: int) -> dict[str, float]:
    """Points (by `key`) of the best player at each position left after teams fill their rosters.

    Starting slots are filled league-wide (dedicated slots first, then the narrowest flex), which
    shows how many starters each position supplies; rosters hold bench players in proportion
    (roster size / starting slots), so that many per position are taken, and the next one is
    the realistic replacement."""
    lineup = [s for s in (info.lineup or DEFAULT_LINEUP) if s in SLOT_ELIGIBLE and s not in ("K", "DEF")] or list(DEFAULT_LINEUP)
    depth = max(1.0, (info.roster_size or len(lineup) * 1.6) / max(info.starter_slots or len(lineup), 1))
    by_pos = {pos: sorted((p[key] for p in players if p["pos"] == pos and p[key] > 0), reverse=True) for pos in ("QB", "RB", "WR", "TE")}
    slots = sorted(lineup * teams, key=lambda s: len(SLOT_ELIGIBLE[s]))
    starters = dict.fromkeys(by_pos, 0)
    for _, pos in sorted(((v, pos) for pos, vals in by_pos.items() for v in vals), reverse=True):
        slot = next((s for s in slots if pos in SLOT_ELIGIBLE[s]), None)
        if slot:
            slots.remove(slot)
            starters[pos] += 1
        if not slots:
            break
    out = {}
    for pos, vals in by_pos.items():
        rostered = round(starters[pos] * depth)
        out[pos] = vals[rostered] if rostered < len(vals) else 0.0
    return out


def expected_above(mean: float, sd: float, replacement_level: float) -> float:
    """E[max(0, X - replacement)] for X ~ Normal(mean, sd): value above replacement, counting upside."""
    if sd <= 0:
        return max(0.0, mean - replacement_level)
    d = (mean - replacement_level) / sd
    return (mean - replacement_level) * 0.5 * (1 + math.erf(d / math.sqrt(2))) + sd * math.exp(-d * d / 2) / math.sqrt(2 * math.pi)


def _sd(ppg: float, games: float, years_out: int = 0) -> float:
    """Spread of a season total from per-game and availability uncertainty."""
    return math.hypot(PPG_SD * games, ppg * GAMES_SD * games) * (1 + YEAR_SD_GROWTH * years_out)


def _season_values(proj: list[dict], info: LeagueInfo, teams: int, curves: dict) -> list[dict]:
    """Each player's rest-of-season and dynasty points above replacement."""
    season = current_season()
    rows = []
    for p in proj:
        games = p.get("future_games") or p["preseason_games"]
        # A full future season at his current rate, playing the games he normally would when active.
        rows.append({**p, "full": p["ppg"] * games, "full_games": games})
    ros_repl = replacement(rows, "rest_of_season", info, teams)
    full_repl = replacement(rows, "full", info, teams)
    out = []
    for p in rows:
        ros_par = expected_above(p["rest_of_season"], _sd(p["ppg"], p["games_left"]), ros_repl.get(p["pos"], 0.0))
        dynasty, total, age = ros_par, p["full"], p["age"]
        for y in range(1, YEARS + 1):
            total *= _curve(curves, p["pos"], (age or 0) + y - 1) if age else 1.0
            sd = _sd(total / max(p["full_games"], 1), p["full_games"], y)
            dynasty += DISCOUNT ** y * expected_above(total, sd, full_repl.get(p["pos"], 0.0))
        out.append({**p, "ros_par": ros_par, "dynasty_par": dynasty, "season": season})
    return out


def model_book(info: LeagueInfo, teams: int, cache: DiskCache, dynasty: bool = True) -> ValueBook:
    """A ValueBook from the model, keyed by this league's platform player ids."""
    proj = projections(info.ppr, cache)
    season = current_season()
    curves = cache.get_or_fetch(f"model-age-curves-v2-rec{info.ppr}", lambda: age_curves(info.ppr, cache, season - 1),
                                max_age=7 * 24 * 3600)
    curves = {pos: {int(a): v for a, v in c.items()} for pos, c in curves.items()}  # JSON keys come back as strings
    vals = _season_values(proj, info, teams, curves)
    top_ros = max((v["ros_par"] for v in vals), default=1) or 1
    top_dyn = max((v["dynasty_par"] for v in vals), default=1) or 1
    id_field = "espn" if info.platform == "espn" else "sleeper"
    book = ValueBook(source="model")
    rookie_year = {pid: r.get("rookie_year") for pid, r in week1_rosters(season, cache).items()}
    for v in vals:
        pid = v.get(id_field)
        if not pid:
            continue
        redraft = round(SCALE * v["ros_par"] / top_ros)
        book.players[str(pid)] = PlayerValue(
            name=v["name"], position=v["pos"], value=round(SCALE * v["dynasty_par"] / top_dyn) if dynasty else redraft,
            redraft=redraft, age=v["age"], trend_30d=0, rookie_year=rookie_year.get(v["id"]),
        )
    if dynasty:
        book.picks = pick_values(vals, teams, season, top_dyn)
    return book


def pick_values(vals: list[dict], teams: int, season: int, top: float) -> dict[str, int]:
    """Rookie-draft picks valued as the rookie the model expects at that spot: the k-th best of this
    year's rookie class, a year further out for each later draft."""
    class_ = sorted((v["dynasty_par"] for v in vals if v.get("rookie")), reverse=True)
    if not class_:
        return {}
    out = {}
    for years_out, draft in enumerate(range(season + 1, season + 4), start=1):
        for rnd in range(1, PICK_ROUNDS + 1):
            for tier, spot in (*TIER_POSITION.items(), (None, 1 / 2)):
                k = int((rnd - 1) * teams + spot * teams)
                v = class_[k] if k < len(class_) else class_[-1] * 0.5
                label = f"{draft} {ordinal(rnd)}" + (f" ({tier})" if tier else "")
                out[label] = round(SCALE * v * DISCOUNT ** years_out / top)
    return out


def model_vs_market(model: ValueBook, market: ValueBook, positions=("QB", "RB", "WR", "TE"), top: int = 250) -> list[dict]:
    """Players the model and the market (FantasyCalc) rank most differently, within each position.
    Positive gap = the model likes him more (a buy), negative = less (a sell)."""
    shared = [pid for pid in model.players if pid in market.players and model.players[pid].position in positions]
    rows = []
    for pos in positions:
        group = [pid for pid in shared if model.players[pid].position == pos]
        m_rank = {pid: i for i, pid in enumerate(sorted(group, key=lambda p: -model.players[p].value), 1)}
        k_rank = {pid: i for i, pid in enumerate(sorted(group, key=lambda p: -market.players[p].value), 1)}
        for pid in group:
            if min(m_rank[pid], k_rank[pid]) <= top // 4:
                p = model.players[pid]
                rows.append({"id": pid, "player": f"{p.name} ({pos})", "model_rank": f"{pos}{m_rank[pid]}",
                             "market_rank": f"{pos}{k_rank[pid]}", "gap": k_rank[pid] - m_rank[pid]})
    return sorted(rows, key=lambda r: -abs(r["gap"]))
