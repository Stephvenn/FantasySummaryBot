"""Where each matchup stands between NFL game days: points banked, starters left, the chance of winning, and what moved it.

Everything is worked out as of a cutoff, the first kickoff of the game day a post is for. A starter whose game kicked off
before the cutoff counts with the points he scored; the rest count with their projection. Each starter's spread grows with
his projection, scaled so that a full lineup's spread matches how much the league's teams vary week to week.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from statistics import mean, pstdev
from zoneinfo import ZoneInfo

from ..model.data import team_code
from ..models import PlayerLine, Side

EASTERN = ZoneInfo("America/New_York")
RULED_OUT = {"OUT", "IR", "INJURY_RESERVE", "SUSPENSION", "SUS", "PUP", "NA", "DNR", "COV"}
DOUBTFUL = {"DOUBTFUL", "D"}
QUESTIONABLE = {"QUESTIONABLE", "Q"}
DOUBTFUL_SHARE = 0.25
LIVE = (0.03, 0.97)
WATCH_STARTERS = 6


def kickoffs(games: list[dict], season: int, week: int) -> dict[str, datetime]:
    """Each NFL team's kickoff (UTC) in `week`, from nflverse schedule rows."""
    out = {}
    for g in games:
        if str(g.get("season")) != str(season) or g.get("game_type") != "REG" or str(g.get("week")) != str(week) or not g.get("gameday"):
            continue
        hh, mm = (int(x) for x in (g.get("gametime") or "13:00").split(":")[:2])
        kick = datetime.combine(date.fromisoformat(g["gameday"]), time(hh, mm), EASTERN).astimezone(timezone.utc)
        for team in (g["home_team"], g["away_team"]):
            out[team_code(team)] = kick
    return out


def opponents(games: list[dict], season: int, week: int) -> dict[str, str]:
    out = {}
    for g in games:
        if str(g.get("season")) == str(season) and g.get("game_type") == "REG" and str(g.get("week")) == str(week):
            h, a = team_code(g["home_team"]), team_code(g["away_team"])
            out[h], out[a] = a, h
    return out


def game_days(kicks: dict[str, datetime]) -> list[date]:
    return sorted({k.astimezone(EASTERN).date() for k in kicks.values()})


def day_start(kicks: dict[str, datetime], day: date) -> datetime:
    return min(k for k in kicks.values() if k.astimezone(EASTERN).date() == day)


def when(kick: datetime) -> str:
    """'Sunday 1pm', 'Sunday 4:25pm', 'Monday night'."""
    t = kick.astimezone(EASTERN)
    if t.hour >= 19:
        return f"{t:%A} night"
    clock = f"{t.hour % 12 or 12}" + (f":{t.minute:02d}" if t.minute else "") + ("pm" if t.hour >= 12 else "am")
    return f"{t:%A} {clock}"


def health(p: PlayerLine) -> str:
    s = (p.injury_status or "").upper().replace(" ", "_")
    return "out" if s in RULED_OUT else "doubtful" if s in DOUBTFUL else "questionable" if s in QUESTIONABLE else ""


def expected(p: PlayerLine) -> float:
    proj = max(p.projected or 0.0, 0.0)
    return {"out": 0.0, "doubtful": DOUBTFUL_SHARE * proj}.get(health(p), proj)


def spread_factor(team_scores: dict[str, list[float]]) -> float:
    """Variance per projected point: a team's week-to-week spread squared over its average score."""
    spreads = [pstdev(s) for s in team_scores.values() if len(s) >= 3]
    scores = [x for s in team_scores.values() for x in s]
    if not spreads or not scores or mean(scores) <= 0:
        return 3.5
    return mean(spreads) ** 2 / mean(scores)


@dataclass(frozen=True)
class Standing:
    team: str
    banked: float
    left: tuple[PlayerLine, ...]
    no_game: tuple[PlayerLine, ...]
    expected_left: float
    variance: float

    @property
    def projected_final(self) -> float:
        return self.banked + self.expected_left


def stand(side: Side, kicks: dict[str, datetime], cutoff: datetime, k: float) -> Standing:
    banked, left, no_game = 0.0, [], []
    for p in side.lineup:
        if not p.starter:
            continue
        kick = kicks.get(team_code(p.pro_team))
        if kick is None:
            no_game.append(p)
            banked += p.points
        elif kick < cutoff:
            banked += p.points
        else:
            left.append(p)
    exp = sum(expected(p) for p in left)
    return Standing(side.team_id, round(banked, 2), tuple(left), tuple(no_game), round(exp, 2), k * exp)


def chance(a: Standing, b: Standing) -> float:
    """The probability that `a` finishes ahead of `b`."""
    diff = a.projected_final - b.projected_final
    var = a.variance + b.variance
    if var <= 0:
        return 1.0 if diff > 0 else 0.0 if diff < 0 else 0.5
    return 0.5 * (1 + math.erf(diff / math.sqrt(2 * var)))


def decided(a: Standing, b: Standing) -> bool:
    """Nothing left can change it: the trailing side has no one left to play."""
    if a.banked == b.banked:
        return not a.left and not b.left
    trail = a if a.banked < b.banked else b
    return not trail.left


def movers(side: Side, kicks: dict[str, datetime], start: datetime, end: datetime, n: int = 2) -> list[dict]:
    """The starters who played between `start` and `end` and beat or missed their projection by the most."""
    rows = []
    for p in side.lineup:
        kick = kicks.get(team_code(p.pro_team))
        if p.starter and kick is not None and start <= kick < end and p.projected is not None:
            rows.append({"player": p.name, "position": p.position, "points": round(p.points, 1),
                         "projected": round(p.projected, 1), "vs_projection": round(p.points - p.projected, 1)})
    return sorted(rows, key=lambda r: -abs(r["vs_projection"]))[:n]


def watch_game(pairs: list[tuple[Side, Side, float]], kicks: dict[str, datetime], opp: dict[str, str], day: date,
               names: dict[str, str]) -> dict | None:
    """The NFL game on `day` that matters most: projected points of starters in close matchups, weighted by how close."""
    weight: dict[tuple[str, str], float] = defaultdict(float)
    who: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for a, b, p in pairs:
        if not LIVE[0] < p < LIVE[1]:
            continue
        for side, rival in ((a, b), (b, a)):
            for pl in side.lineup:
                code = team_code(pl.pro_team)
                kick = kicks.get(code)
                if not pl.starter or kick is None or kick.astimezone(EASTERN).date() != day or code not in opp:
                    continue
                game = tuple(sorted((code, opp[code])))
                weight[game] += expected(pl) * 4 * p * (1 - p)
                who[game].append({"team": names[side.team_id], "against": names[rival.team_id], "player": pl.name,
                                  "position": pl.position, "projected": round(expected(pl), 1)})
    if not weight:
        return None
    game = max(weight, key=weight.get)
    return {"game": f"{game[0]} vs {game[1]}", "kickoff": when(kicks[game[0]]),
            "starters": sorted(who[game], key=lambda r: -r["projected"])[:WATCH_STARTERS]}


def alarms(side: Side, now: Standing, starter_slots: int | None) -> list[str]:
    """What the manager can still fix before the players lock."""
    out = []
    for p in now.left:
        if (h := health(p)):
            out.append(f"{p.name} ({p.position}) is listed {h}")
    for p in now.no_game:
        if not p.points:
            out.append(f"{p.name} ({p.position}) has no NFL game this week" if p.pro_team else f"{p.name} ({p.position}) is not on an NFL team")
    starters = [p for p in side.lineup if p.starter]
    if starter_slots and len(starters) < starter_slots:
        out.append(f"{starter_slots - len(starters)} empty starting spot(s)")
    return out


def team_means(team_scores: dict[str, list[float]]) -> dict[str, float]:
    return {t: mean(s) for t, s in team_scores.items() if s}
