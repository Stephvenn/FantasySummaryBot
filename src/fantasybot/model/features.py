"""Turn nflverse data into one feature row per player per season, using only what was known before that season's week 1 (prior seasons, the week-1 roster and depth chart, and the week-1 Vegas lines)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

PEAK_AGE = {"QB": 28, "RB": 25, "WR": 26, "TE": 27}
# INA is decided on game day, so it counts as active rather than leak that decision.
ACTIVE = {"ACT", "INA", ""}
# Before 2017, roster files carry a season-level status, not a week-1 one.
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
        self.implied_week1: dict[str, float] = {}
        reg = [g for g in games if int(g["season"]) == season and g["game_type"] == "REG"]
        for g in sorted(reg, key=lambda g: int(g["week"])):
            h, a = g["home_team"], g["away_team"]
            if g["total_line"] and g["spread_line"] and h not in self.implied_week1:
                total, spread = float(g["total_line"]), float(g["spread_line"])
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
    games: int | None = None
    ppg: float | None = None
    total: float | None = None


VETERAN_FEATURES = (
    "ppg1", "ppg3", "ppg3_sq", "games1", "games3", "age_dev", "age_over", "pick", "team_change", "depth", "starter",
)
ROOKIE_FEATURES = ("pick", "depth")
AVAILABILITY_FEATURES = ("inactive",)


def build_rows(target: int, history: dict[int, SeasonData], rosters: dict[str, dict], schedule_season: SeasonData) -> list[Row]:
    """Feature rows for every relevant player on a week-1 roster in season `target`."""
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
            continue
        if not rookie and not played_recently:
            continue
        if rookie and not (info.get("draft_pick") and info["draft_pick"] <= 200):
            continue
        age = _age(info.get("birth", ""), target)
        last = past.get(target - 1)
        listed = info.get("status", "") in ACTIVE or target < FIRST_STATUS_SEASON
        depth = schedule_season.depth.get(pid, 3) if listed else 3
        x = {
            "pick": math.log(info.get("draft_pick") or 260),
            # Inactive players count as unlisted every season: charts through 2024 never list them, the 2025+ snapshots do.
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
