"""Turn nflverse data into one feature row per player per season, using only what was known
before that season's week 1 (prior seasons, the week-1 roster and depth chart, and the
week-1 Vegas lines).

The same code builds training rows for past seasons (with the real outcome attached) and
prediction rows for the season ahead, so the backtest measures exactly what the live model does."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

PEAK_AGE = {"QB": 28, "RB": 25, "WR": 26, "TE": 27}
LEAGUE_AVG_POINTS = 22.0  # a team's points per game, when there's nothing better
# Week-1 roster statuses that mean the player is on the active roster. INA (inactive for the
# week-1 game) is decided on game day, so it counts as active rather than leak that decision.
ACTIVE = {"ACT", "INA", ""}
# Earlier roster files carry a season-level status, not a week-1 one (2016 has players marked
# on reserve who played week 1); from 2017 on, no non-active week-1 player recorded a stat that week.
FIRST_STATUS_SEASON = 2017


def season_games(season: int) -> int:
    return 17 if season >= 2021 else 16


def points(row: dict, rec: float) -> float:
    """Fantasy points for any points-per-reception setting (nflverse's standard points + receptions)."""
    return row["fantasy_points"] + rec * row["receptions"]


@dataclass
class Line:
    """One player's regular season."""

    pos: str
    team: str = ""
    games: int = 0
    pts: float = 0.0

    @property
    def ppg(self) -> float:
        return self.pts / self.games if self.games else 0.0


class SeasonData:
    """One season's player lines, preseason depth chart and week-1 Vegas lines, at a given points-per-reception."""

    def __init__(self, season: int, stats: list[dict], games: list[dict], rec: float, depth: dict[str, int] | None = None):
        """`depth`: going into this season, each player's depth chart rank (1 = starter)."""
        self.season = season
        self.lines: dict[str, Line] = {}
        for r in sorted(stats, key=lambda r: r["week"]):
            ln = self.lines.setdefault(r["id"], Line(pos=r["pos"]))
            ln.team, ln.games, ln.pts = r["team"], ln.games + 1, ln.pts + points(r, rec)
        self.depth = depth or {}
        # Each team's implied points in its first game (half the total, adjusted by the spread).
        self.implied_week1: dict[str, float] = {}
        reg = [g for g in games if int(g["season"]) == season and g["game_type"] == "REG"]
        for g in sorted(reg, key=lambda g: int(g["week"])):
            h, a = g["home_team"], g["away_team"]
            if g["total_line"] and g["spread_line"] and h not in self.implied_week1:
                total, spread = float(g["total_line"]), float(g["spread_line"])  # spread_line > 0: home favoured
                self.implied_week1[h], self.implied_week1[a] = total / 2 + spread / 2, total / 2 - spread / 2


def _age(birth: str, season: int) -> float | None:
    try:
        y, m, d = (int(x) for x in birth[:10].split("-"))
    except (ValueError, AttributeError):
        return None
    return (date(season, 9, 1) - date(y, m, d)).days / 365.25


@dataclass
class Row:
    id: str
    name: str
    pos: str
    season: int
    rookie: bool
    x: dict[str, float]
    ids: dict[str, str | None] = field(default_factory=dict)
    # Outcomes (filled in for past seasons only)
    games: int | None = None
    ppg: float | None = None
    total: float | None = None


# Chosen by backtest (model/backtest.py --ablate) on 2016-2022: each feature here helped predict past
# seasons. Tried and dropped because they added nothing on top of these: usage shares and opportunities
# per game, expected fantasy points (ffverse), snap share, injury-report history, combine athleticism,
# scoring trend, recency-weighted training, interaction terms, boosted trees, a direct season-total
# target, a two-part games model, teammate competition at the position, the starting QB's scoring,
# team pass rate, team scoring, schedule strength, coaching, QB and vacated-target changes, and
# experience. The team's Vegas total (implied points) was in an earlier version: it is betting-market data and added nothing
# (holdout rank correlation 0.630 with and without it), so it was dropped to keep the model strictly independent. Contracts weren't usable: no free, current, plain-text copy with signing dates.
# ppg3_sq lets elite production hold up better than a straight line allows: without it the model
# under-projected top players by ~0.9 ppg (half that with it), and ranked them slightly worse.
VETERAN_FEATURES = (
    "ppg1", "ppg3", "ppg3_sq", "games1", "games3", "age_dev", "age_over", "pick", "team_change", "depth", "starter",
)
ROOKIE_FEATURES = ("pick", "depth")
# Only the games-played models use these: not being on the active roster going into week 1
# (injured reserve, PUP, suspended, released, practice squad or unsigned) says little about
# scoring once a player is back, but a lot about how many games he'll play.
AVAILABILITY_FEATURES = ("inactive",)


def build_rows(target: int, history: dict[int, SeasonData], rosters: dict[str, dict], schedule_season: SeasonData) -> list[Row]:
    """Feature rows for every relevant player on a week-1 roster in season `target`.

    history: SeasonData for target-1, target-2, target-3 (whatever exists).
    rosters: week-1 rosters of the target season. schedule_season: the target season's
    depth chart and week-1 lines (its results are not used)."""
    if target - 1 not in history:
        return []
    weights = {target - 1: 3, target - 2: 2, target - 3: 1}
    rows = []
    for pid, info in rosters.items():
        pos, team = info["pos"], info["team"]
        past = {s: h.lines[pid] for s, h in history.items() if s in weights and pid in h.lines}
        rookie = info.get("rookie_year") == target or (not past and (info.get("years_exp") or 0) == 0)
        played_recently = any(ln.games >= 4 for ln in past.values())
        if info.get("status") == "FA":
            continue  # signed after his team's opener: not knowable going into the season
        if not rookie and not played_recently:
            continue  # not fantasy-relevant
        if rookie and not (info.get("draft_pick") and info["draft_pick"] <= 200):
            continue  # undrafted / late rookies: too noisy to model
        age = _age(info.get("birth", ""), target)
        last = past.get(target - 1)
        listed = info.get("status", "") in ACTIVE or target < FIRST_STATUS_SEASON
        depth = schedule_season.depth.get(pid, 3) if listed else 3
        x = {
            "pick": math.log(info.get("draft_pick") or 260),
            # Going into the season: starter (1), backup (2), deeper or unlisted (3). Players not on the active roster count as
            # unlisted in every season: charts through 2024 never list them, but the dated snapshots since 2025 do, and the model
            # must see the same thing in training as it does live.
            "depth": float(min(depth, 3)) if schedule_season.depth else 2.0,
            "starter": float(depth == 1),
            "inactive": float(target >= FIRST_STATUS_SEASON and info.get("status", "") not in ACTIVE),
        }
        if not rookie:
            ppg3_w = sum(weights[s] * ln.games for s, ln in past.items())
            x.update({
                "ppg1": last.ppg if last else 0.0,
                "ppg3": (ppg3 := sum(weights[s] * ln.pts for s, ln in past.items()) / ppg3_w if ppg3_w else 0.0),
                "ppg3_sq": ppg3 * ppg3 / 10,
                "games1": (last.games if last else 0) / season_games(target - 1),
                "games3": sum(ln.games for ln in past.values()) / sum(season_games(s) for s in past),
                "age_dev": (age - PEAK_AGE[pos]) if age else 0.0,
                "age_over": max(0.0, (age or 0) - PEAK_AGE[pos]) ** 2,
                "team_change": float(bool(last and last.team) and last.team != team),
            })
        rows.append(Row(pid, info["name"], pos, target, rookie, x, {"sleeper": info.get("sleeper_id"), "espn": info.get("espn_id")}))
    return rows


def attach_outcomes(rows: list[Row], actual: SeasonData) -> None:
    for r in rows:
        ln = actual.lines.get(r.id)
        r.games = ln.games if ln else 0
        r.total = ln.pts if ln else 0.0
        r.ppg = ln.ppg if ln and ln.games else None
