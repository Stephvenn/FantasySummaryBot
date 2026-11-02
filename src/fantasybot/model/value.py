"""Turn the model's projections into player and draft-pick values for one league's settings,
in the same shape as FantasyCalc's (values.ValueBook), so every tool can use either.

- This season (redraft) value: expected rest-of-season points above replacement, where
  replacement is the best player at the position you could realistically pick up: the next one
  after the players teams typically roster there, given the league's starting lineup and bench
  size (in superflex, teams stash quarterbacks, so the free one is far worse). "Expected" counts the
  uncertainty: a player projected near replacement still has a real chance of finishing well
  above it, and you keep that upside (if he busts, you start someone else), so his value is
  the average of max(0, points - replacement) over the range of outcomes, not just of his mean.
- Dynasty value: this season's plus the next four seasons' points above replacement, each
  season aged on a curve fitted from real careers, then scaled by how much of that projection
  players like him actually delivered (`calibration`): projected futures fade faster than
  projected for veterans (lost jobs, injuries), while rookies beat their projections in their
  first two seasons. One flat discount for everyone undervalued rookies about 1.7x.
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
YEARS = 4  # future seasons counted in dynasty value (the calibration data covers this season + 4)
FALLBACK_FADE = 0.75  # per future season, only if there's no calibration data yet
AGE_GROUPS = ((0, "rookie"), (24, "24 and under"), (28, "25-28"), (99, "29 and up"))
# Rookies are split by draft slot: a first-round pick and a fourth-rounder the team may never play deliver very differently.
ROOKIE_TIERS = ((32, "rookie, first round"), (100, "rookie, rounds 2-3"), (999, "rookie, later picks"))
# Projection uncertainty, measured on the walk-forward backtest (draftable players, 2016-2025): how far actual
# points per game landed from the projection by position (the spread is smaller for TE, larger for RB), and games
# played, which misses by about 4 games whatever the expectation (a share of the expected games understates it for
# players expected to miss time). Each season further out is less certain still.
PPG_SD = {"QB": 3.6, "RB": 3.9, "WR": 3.4, "TE": 2.9}
DEFAULT_PPG_SD = 3.4
GAMES_SD = 0.3  # of the expected games, for short stretches (rest of the season)...
GAMES_SD_FLOOR, GAMES_SD_CAP = 2.0, 4.0  # ...but never under 2 games or over 4
YEAR_SD_GROWTH = 0.35
MIN_PAIRS = 30
MAX_FACTOR = 1.5  # calibration factors never mark a group up by more than this
SHRINK_PLAYERS = 40  # a position's factor counts as much as the pooled age group's once it has this many player-seasons
OLDER, OLDER_FROM = -1, -2  # age-curve keys: the pooled rate past the data, and the age it starts at
PICK_ROUNDS = 5
TIER_POSITION = {"Early": 1 / 6, "Mid": 1 / 2, "Late": 5 / 6}  # where in the round a tiered pick lands
DEFAULT_LINEUP = ("QB", "RB", "RB", "WR", "WR", "TE", "FLEX")


# Typical fantasy production by age (peak = 100): approximations of the shapes commonly reported
# for each position. Used as a prior: the curves the model uses are half these, half fitted from
# our own data (see age_curves). In backtests (next 4 seasons, start seasons 2016-21) the 50/50
# blend predicted as well as either alone (rank corr 0.592 vs 0.590 fitted, 0.592 typical; no aging
# 0.565), and it fixes the fitted QB curve's artifact (a peak at 24, from backups losing jobs).
TYPICAL_AGING = {
    "QB": {21: 70, 22: 76, 23: 82, 24: 87, 25: 91, 26: 95, 27: 98, 28: 100, 29: 100, 30: 100, 31: 99, 32: 98, 33: 96,
           34: 93, 35: 89, 36: 84, 37: 78, 38: 70, 39: 60, 40: 50, 41: 40, 42: 30, 43: 22},
    "RB": {21: 80, 22: 88, 23: 95, 24: 100, 25: 100, 26: 98, 27: 94, 28: 87, 29: 78, 30: 67, 31: 55, 32: 42, 33: 30, 34: 20, 35: 12},
    "WR": {21: 72, 22: 80, 23: 88, 24: 94, 25: 98, 26: 100, 27: 100, 28: 98, 29: 94, 30: 88, 31: 80, 32: 70, 33: 58, 34: 45,
           35: 33, 36: 22, 37: 14},
    "TE": {21: 60, 22: 68, 23: 76, 24: 84, 25: 91, 26: 96, 27: 100, 28: 100, 29: 98, 30: 94, 31: 88, 32: 80, 33: 70, 34: 58,
           35: 45, 36: 33},
}
PRIOR_WEIGHT = 0.5


def age_curves(rec: float, cache: DiskCache, last: int) -> dict[str, dict[int, float]]:
    """Yearly production multipliers by position and age: our fitted curves blended with the typical ones."""
    fitted = fitted_age_curves(rec, cache, last)
    out = {}
    for pos, idx in TYPICAL_AGING.items():
        typical = {a: idx[a + 1] / idx[a] for a in idx if a + 1 in idx}
        out[pos] = {a: PRIOR_WEIGHT * t + (1 - PRIOR_WEIGHT) * _curve(fitted, pos, a) for a, t in typical.items()}
    return out


def fitted_age_curves(rec: float, cache: DiskCache, last: int) -> dict[str, dict[int, float]]:
    """How a player's points change with one more year of age, by position, from every career since
    2010: next season's points over this season's at each age, divided by the same ratio for all
    ages at the position. Dividing removes regression to the mean (good seasons are followed by
    ordinary ones at any age), which the projection already accounts for, leaving the aging effect.
    Players who didn't play the next season count as zero, so retirement and lost jobs are part of
    it. Neighbouring ages are pooled (3-year window) to smooth noise. Ages past the last one with
    enough data are pooled into a single "older" rate (OLDER key), applied for every further year,
    so a 41-year-old quarterback keeps declining instead of aging like a 37-year-old."""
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
        if ok:
            last = max(ok)
            older = [(n, d) for a, (n, d, _) in by_age.items() if a > last + 1 and d]  # +1: past the pooling window
            n, d = sum(x for x, _ in older), sum(y for _, y in older)
            curves[pos][OLDER] = min(curves[pos][last], max(0.3, n / d / overall)) if d else curves[pos][last] * 0.8
            curves[pos][OLDER_FROM] = last + 1
    return curves


def _curve(curves: dict, pos: str, age: float | None) -> float:
    pos_curve = curves.get(pos) or {}
    if not age or not pos_curve:
        return 1.0
    a = int(age)
    if OLDER in pos_curve and a >= pos_curve[OLDER_FROM]:
        return pos_curve[OLDER]
    if a in pos_curve:
        return pos_curve[a]
    ages = [k for k in pos_curve if k >= 0]
    return pos_curve[min(ages, key=lambda k: abs(k - a))]


def roster_counts(rosters: dict[str, list]) -> dict[str, int]:
    """How many players the league actually rosters at each position."""
    counts: dict[str, int] = defaultdict(int)
    for players in rosters.values():
        for p in players:
            counts[p.position] += 1
    return dict(counts)


def replacement(players: list[dict], key: str, info: LeagueInfo, teams: int, rostered: dict[str, int] | None = None) -> dict[str, float]:
    """Points (by `key`) of the best player at each position left after teams fill their rosters.

    `rostered`: how many the league really rosters per position (the best guide: some leagues stash
    four quarterbacks a team, others one). Without it, starting slots are filled league-wide
    (dedicated slots first, then the narrowest flex) to see how many starters each position
    supplies, and benches are assumed to hold players in the same proportion."""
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
        taken = rostered[pos] if rostered and rostered.get(pos) else round(starters[pos] * depth)
        out[pos] = vals[taken] if taken < len(vals) else 0.0
    return out


def expected_above(mean: float, sd: float, replacement_level: float) -> float:
    """E[max(0, X - replacement)] for X ~ Normal(mean, sd): value above replacement, counting upside."""
    if sd <= 0:
        return max(0.0, mean - replacement_level)
    d = (mean - replacement_level) / sd
    return (mean - replacement_level) * 0.5 * (1 + math.erf(d / math.sqrt(2))) + sd * math.exp(-d * d / 2) / math.sqrt(2 * math.pi)


def _sd(ppg: float, games: float, years_out: int = 0, pos: str | None = None) -> float:
    """Spread of a season total from per-game and availability uncertainty."""
    games_sd = min(GAMES_SD_CAP, max(GAMES_SD * games, GAMES_SD_FLOOR))
    return math.hypot(PPG_SD.get(pos, DEFAULT_PPG_SD) * games, ppg * games_sd) * (1 + YEAR_SD_GROWTH * years_out)


def age_group(rookie: bool, age: float | None, pick: int | None = None) -> str:
    if rookie:
        return next(name for limit, name in ROOKIE_TIERS if (pick or 999) <= limit)
    return next(name for limit, name in AGE_GROUPS[1:] if (age or 27) <= limit)


def _future_surplus(pos: str, age: float | None, ppg: float, games: float, this_season: float, repl: dict, curves: dict) -> list[float]:
    """Expected points above replacement this season (given) and each of the next YEARS seasons."""
    yearly, total = [this_season], ppg * games
    for y in range(1, YEARS + 1):
        total *= _curve(curves, pos, (age or 0) + y - 1) if age else 1.0
        yearly.append(expected_above(total, _sd(total / max(games, 1), games, y, pos), repl.get(pos, 0.0)))
    return yearly


def calibration_cells(rec: float, cache: DiskCache, last: int, weeks_in: int = 0, teams: int = 12) -> list[dict]:
    """One record per past player-season: his group, position, start season, the points above replacement projected
    for this season and the next YEARS (`projected`), and what he actually delivered (`actual`). Delivered / projected points above replacement, by age group and years out, over every past
    start season whose next YEARS+1 seasons are complete. Each start season is projected exactly as
    now: the model trained, and the age curves fitted, on earlier seasons only, and after the same
    number of weeks (`weeks_in`) with those games blended in, so a player's hot start isn't
    credited twice (once in his projection, again in the calibration)."""
    from .data import weekly_stats
    from .features import Row, attach_outcomes, build_rows, points
    from .fit import Projector
    from .project import FUTURE_PRIOR_GAMES, TRAIN_FROM, blend_ppg

    data, rosters = season_data(range(HISTORY_FROM, last + 1), rec, cache)
    info = LeagueInfo(name="calibration", platform="sleeper", sport="nfl", season=0, current_week=0, reg_season_weeks=14,
                      playoff_teams=6, lineup=DEFAULT_LINEUP, roster_size=16, starter_slots=len(DEFAULT_LINEUP))
    rows_by = {}
    for s in range(TRAIN_FROM, last + 1):
        rows = build_rows(s, {y: data[y] for y in (s - 1, s - 2, s - 3) if y in data}, rosters[s], data[s])
        attach_outcomes(rows, data[s])
        rows_by[s] = rows
    cells = []
    for start in range(TRAIN_FROM + 1, last - YEARS + 1):
        model = Projector().fit([r for y, rows in rows_by.items() if y < start for r in rows])
        curves = age_curves(rec, cache, start - 1)
        proj = []
        early: dict[str, list[float]] = defaultdict(list)
        for w in weekly_stats(start, cache) if weeks_in else []:
            if w["week"] <= weeks_in:
                early[w["id"]].append(points(w, rec))
        for r in rows_by[start]:
            ppg, games = model.project(r)
            rate = blend_ppg(ppg, sum(early[r.id]), len(early[r.id]), FUTURE_PRIOR_GAMES) if weeks_in else ppg
            ppg = blend_ppg(ppg, sum(early[r.id]), len(early[r.id])) if weeks_in else ppg
            active = model.project(Row(r.id, r.name, r.pos, start, r.rookie, {**r.x, "inactive": 0.0}))[1]
            info_ = rosters[start].get(r.id) or {}
            birth = info_.get("birth") or ""
            proj.append({"id": r.id, "pos": r.pos, "rookie": r.rookie, "ppg": ppg, "rate": rate, "games": games, "active": active, "pick": info_.get("draft_pick"),
                         "age": start - int(birth[:4]) if len(birth) >= 4 else None, "now": ppg * games})
        repl = replacement(proj, "now", info, teams)
        actual_repl = {s: replacement([{"pos": ln.pos, "pts": ln.pts} for ln in data[s].lines.values()], "pts", info, teams)
                       for s in range(start, start + YEARS + 1)}
        for p in proj:
            first = expected_above(p["now"], _sd(p["ppg"], p["games"], 0, p["pos"]), repl[p["pos"]])
            yearly = _future_surplus(p["pos"], p["age"], p["rate"], p["active"], first, repl, curves)
            actual = [max(0.0, ((data[start + y].lines.get(p["id"])).pts if data[start + y].lines.get(p["id"]) else 0.0)
                          - actual_repl[start + y].get(p["pos"], 0.0)) for y in range(YEARS + 1)]
            cells.append({"start": start, "group": age_group(p["rookie"], p["age"], p["pick"]), "pos": p["pos"], "projected": yearly, "actual": actual})
    return cells


def fit_factors(cells: list[dict], by_position: bool = True) -> dict[str, list[float]]:
    """Calibration factors (delivered / projected) by age group, and by age group and position."""
    sums: dict[str, list[list[float]]] = defaultdict(lambda: [[0.0, 0.0] for _ in range(YEARS + 1)])
    by_pos: dict[str, list[list[float]]] = defaultdict(lambda: [[0.0, 0.0] for _ in range(YEARS + 1)])
    count: dict[str, int] = defaultdict(int)
    for c in cells:
        key = f"{c['group']}|{c['pos']}"
        count[key] += 1
        for table in (sums[c["group"]], by_pos[key]):
            for y in range(YEARS + 1):
                table[y][0] += c["projected"][y]
                table[y][1] += c["actual"][y]
    ratio = lambda years: [d / pr if pr else 1.0 for pr, d in years]  # noqa: E731
    out = {g: [min(f, MAX_FACTOR) for f in ratio(years)] for g, years in sums.items()}
    if not by_position:
        return out
    # By position too (a QB rookie and a WR rookie aren't alike), pulled toward the age group's pooled factor by how few
    # players the cell rests on, and capped: a handful of big hits shouldn't mark a whole group up.
    # Not for rookies: on seasons held out of the fit, position factors made rookie QBs' errors worse (RMSE 240 vs 225 pooled),
    # so rookies are grouped by draft slot only.
    for key, years in by_pos.items():
        if key.startswith("rookie"):
            continue
        w = count[key] / (count[key] + SHRINK_PLAYERS)
        out[key] = [min(MAX_FACTOR, w * f + (1 - w) * g) for f, g in zip(ratio(years), out[key.split("|")[0]])]
    return out


def calibration(rec: float, cache: DiskCache, last: int, weeks_in: int = 0, teams: int = 12) -> dict[str, list[float]]:
    """Delivered / projected points above replacement, by age group and position, and years out, over every past start
    season whose next YEARS+1 seasons are complete (see calibration_cells).

    Position factors are kept on purpose: positions age and deliver differently (a rookie QB and a rookie RB aren't alike), and
    each cell is pulled toward its age group's pooled factor by how few players it rests on. On seasons held out of the fit they
    scored the same as pooled age factors (`backtest --calibration`), so this rests on that reasoning, not on a measured gain."""
    return fit_factors(calibration_cells(rec, cache, last, weeks_in, teams))


def _season_values(proj: list[dict], info: LeagueInfo, teams: int, curves: dict, calib: dict[str, list[float]],
                   rostered: dict[str, int] | None = None) -> list[dict]:
    """Each player's rest-of-season and dynasty points above replacement."""
    season = current_season()
    rows = []
    for p in proj:
        games = p.get("future_games") or p["preseason_games"]
        rate = p.get("future_ppg") or p["ppg"]
        # A full future season at his longer-run rate, playing the games he normally would when active.
        rows.append({**p, "full": rate * games, "full_games": games, "future_rate": rate})
    ros_repl = replacement(rows, "rest_of_season", info, teams, rostered)
    full_repl = replacement(rows, "full", info, teams, rostered)
    out = []
    for p in rows:
        ros_par = expected_above(p["rest_of_season"], _sd(p["ppg"], p["games_left"], 0, p["pos"]), ros_repl.get(p["pos"], 0.0))
        yearly = _future_surplus(p["pos"], p["age"], p["future_rate"], p["full_games"], ros_par, full_repl, curves)
        name = age_group(p["rookie"], p["age"], p.get("draft_pick"))
        factors = calib.get(f"{name}|{p['pos']}") or calib.get(name) or [FALLBACK_FADE ** y for y in range(YEARS + 1)]
        # This season is already informed by his actual games, so only later seasons are calibrated.
        dynasty = ros_par + sum(f * v for f, v in zip(factors[1:], yearly[1:]))
        out.append({**p, "ros_par": ros_par, "dynasty_par": dynasty, "season": season, "next_par": yearly[1]})
    return out


def model_book(info: LeagueInfo, teams: int, cache: DiskCache, dynasty: bool = True, rostered: dict[str, int] | None = None) -> ValueBook:
    """A ValueBook from the model, keyed by this league's platform player ids. `rostered`: how many
    players the league rosters at each position (see replacement)."""
    proj = projections(info.ppr, cache)
    season = current_season()
    curves = cache.get_or_fetch(f"model-age-curves-v7-rec{info.ppr}", lambda: age_curves(info.ppr, cache, season - 1),
                                max_age=7 * 24 * 3600)
    curves = {pos: {int(a): v for a, v in c.items()} for pos, c in curves.items()}  # JSON keys come back as strings
    weeks_in = max((p["games_played"] for p in proj), default=0)  # how far into the season we are
    calib = cache.get_or_fetch(f"model-calibration-v11-rec{info.ppr}-wk{weeks_in}",
                               lambda: calibration(info.ppr, cache, season - 1, weeks_in), max_age=7 * 24 * 3600)
    vals = _season_values(proj, info, teams, curves, calib, rostered)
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
        book.surplus[str(pid)] = {"rest_of_season": v["ros_par"], "games_left": v["games_left"],
                                  "next_season": v["next_par"], "next_games": v["full_games"]}
        book.players[str(pid)] = PlayerValue(
            name=v["name"], position=v["pos"], value=round(SCALE * v["dynasty_par"] / top_dyn) if dynasty else redraft,
            redraft=redraft, age=v["age"], trend_30d=0, rookie_year=rookie_year.get(v["id"]),
        )
    if dynasty:
        book.picks = pick_values(vals, teams, season, top_dyn)
    return book


def pick_values(vals: list[dict], teams: int, season: int, top: float) -> dict[str, int]:
    """Rookie-draft picks valued as the rookies taken around that spot, using this year's class as
    the template. The class is ordered as it would have been drafted (by the model's preseason
    projection, i.e. without hindsight), and each pick is the average current value of the rookies
    near its slot, so a pick carries the real mix of hits and busts. Later drafts are a year further off."""
    class_ = [v["dynasty_par"] for v in sorted((v for v in vals if v.get("rookie")),
                                                key=lambda v: -v["preseason_ppg"] * v["preseason_games"])]
    if not class_:
        return {}
    window = max(1, teams // 4)
    out = {}
    for years_out, draft in enumerate(range(season + 1, season + 4), start=1):
        for rnd in range(1, PICK_ROUNDS + 1):
            for tier, spot in (*TIER_POSITION.items(), (None, 1 / 2)):
                k = int((rnd - 1) * teams + spot * teams)
                near = class_[max(0, k - window): k + window + 1] or class_[-1:]
                label = f"{draft} {ordinal(rnd)}" + (f" ({tier})" if tier else "")
                out[label] = round(SCALE * sum(near) / len(near) * FALLBACK_FADE ** (years_out - 1) / top)
    return out


def margin_sd(team_scores: list[float]) -> float:
    """Spread of a game's winning margin: two teams' weekly scores, each varying by their standard
    deviation, so sqrt(2) x the league's weekly score spread (about 25 points when unknown)."""
    if len(team_scores) < 8:
        return 25.0 * math.sqrt(2)
    mean = sum(team_scores) / len(team_scores)
    return math.sqrt(2 * sum((x - mean) ** 2 for x in team_scores) / (len(team_scores) - 1))


def wins_above_replacement(points_above: float, games: float, sd: float) -> float:
    """Fantasy WAR: the extra wins a player's points above replacement add over `games`. Each game
    his extra points per game shift your winning margin, so a coin-flip matchup becomes
    Phi(extra / margin spread); summing the gain over 0.5 across his games gives the wins."""
    if games <= 0 or points_above <= 0:
        return 0.0
    per_game = points_above / games
    return games * (0.5 * (1 + math.erf(per_game / sd / math.sqrt(2))) - 0.5)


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
