"""This season's projections: the backtested model trained on every finished season, then
updated as the season goes by blending each player's preseason projection with what he's
actually scored, and his current roster status."""

from __future__ import annotations

from datetime import date

from ..net import DAILY, DiskCache
from ..weeks import nfl_season
from .data import depth_chart, games, latest_status, week1_rosters, weekly_stats
from .features import ACTIVE, Row, SeasonData, attach_outcomes, build_rows, season_games
from .fit import POSITIONS as POSITIONS_, Projector

HISTORY_FROM = 2010
TRAIN_FROM = 2013
# In-season blending, chosen by backtest (backtest.py --inseason, 2016-2022, cut after weeks 4/6/9):
# a player's actual points per game counts as much as his preseason projection after PRIOR_GAMES
# games, and his share of games played so far as much as the preseason share after PRIOR_WEEKS
# weeks. Rest-of-season rank corr (draftable) after week 6: 0.639, vs 0.515 for preseason only.
PRIOR_GAMES = 3
PRIOR_WEEKS = 4
NOW_INACTIVE_SHARE = 0.3  # on IR, suspended, released or practice squad right now
# For later seasons a hot or cold start should count for less: next season's points per game are
# predicted best when this season's games count as much as the preseason projection after about
# 10 games (backtest, 2016-22, cut after weeks 4/6/9: error 2.73 vs 2.84 with the 3 used above).
FUTURE_PRIOR_GAMES = 10


current_season = nfl_season  # used across model/


def _kickoff(sched: list[dict], season: int) -> str:
    return min((g["gameday"] for g in sched if int(g["season"]) == season and g["gameday"]), default=f"{season}-09-05")


def season_data(seasons: range, rec: float, cache: DiskCache) -> tuple[dict[int, SeasonData], dict[int, dict]]:
    sched = games(cache)
    rosters = {s: week1_rosters(s, cache) for s in seasons}
    data = {s: SeasonData(s, weekly_stats(s, cache), sched, rec, depth_chart(s, _kickoff(sched, s), cache)) for s in seasons}
    return data, rosters


def rows_by_season(data: dict[int, SeasonData], rosters: dict[int, dict], last: int, first: int = TRAIN_FROM) -> dict[int, list[Row]]:
    """Each season's player rows (features from the three seasons before it), with what actually happened attached."""
    out = {}
    for s in range(first, last + 1):
        rows = build_rows(s, {y: data[y] for y in (s - 1, s - 2, s - 3) if y in data}, rosters[s], data[s])
        attach_outcomes(rows, data[s])
        out[s] = rows
    return out


def training_rows(data: dict[int, SeasonData], rosters: dict[int, dict], last: int) -> list[Row]:
    return [r for rows in rows_by_season(data, rosters, last).values() for r in rows]


def blend_ppg(preseason: float, points: float, games: int, prior_games: float = PRIOR_GAMES) -> float:
    """Points per game so far, pulled toward the preseason projection (strongly early, less later)."""
    if prior_games + games == 0:
        return preseason
    return (preseason * prior_games + points) / (prior_games + games)


def project(season: int, rec: float, cache: DiskCache) -> list[dict]:
    """One entry per player: preseason and current points per game, games, rest-of-season points."""
    data, rosters = season_data(range(HISTORY_FROM, season + 1), rec, cache)
    model = Projector().fit(training_rows(data, rosters, season - 1))
    rows = build_rows(season, {y: data[y] for y in (season - 1, season - 2, season - 3) if y in data}, rosters[season], data[season])
    now = data[season]
    weeks_played = max((r["week"] for r in weekly_stats(season, cache)), default=0)
    status = latest_status(season, cache) if weeks_played else {}
    out = []
    projected = set()
    for r in rows:
        pre_ppg, pre_games = model.project(r)
        projected.add(r.id)
        out.append(_entry(r.id, r.name, r.pos, r.rookie, r.ids, rosters[season][r.id], pre_ppg, pre_games / season_games(season),
                          now, status, season, weeks_played))
        # Later seasons: the games he'd play if active (being on IR or suspended now says nothing about 2027).
        active = Row(r.id, r.name, r.pos, r.season, r.rookie, {**r.x, "inactive": 0.0})
        out[-1]["future_games"] = round(model.project(active)[1], 1)
    # Players nobody projected (undrafted, late signers) who are scoring now: start them at a
    # backup-level projection and let their actual games take over.
    backup = {p: sorted(e["preseason_ppg"] for e in out if e["pos"] == p)[len([e for e in out if e["pos"] == p]) // 4] for p in POSITIONS_
              if any(e["pos"] == p for e in out)}
    for pid, ln in now.lines.items():
        info = rosters[season].get(pid) or {}
        if pid not in projected and ln.games >= 2 and ln.pos in backup:
            out.append(_entry(pid, info.get("name", pid), ln.pos, False, {"sleeper": info.get("sleeper_id"), "espn": info.get("espn_id")},
                              info, backup[ln.pos], 0.5, now, status, season, weeks_played))
    return out


def _entry(pid: str, name: str, pos: str, rookie: bool, ids: dict, info: dict, pre_ppg: float, pre_share: float,
           now: SeasonData, status: dict, season: int, weeks_played: int) -> dict:
    ln = now.lines.get(pid)
    played, pts = (ln.games, ln.pts) if ln else (0, 0.0)
    st = status.get(pid, {})
    share = blend_share(pre_share, played, weeks_played)
    if weeks_played and st and st["status"] not in ACTIVE:
        share *= NOW_INACTIVE_SHARE
    ppg = blend_ppg(pre_ppg, pts, played)
    # The team's games left (17 games over 18 weeks, one of them a bye) times the share he'll play.
    left = share * season_games(season) * max(season_games(season) + 1 - weeks_played, 0) / (season_games(season) + 1)
    return {
        "id": pid, "name": name, "pos": pos, "rookie": rookie, "draft_pick": info.get("draft_pick"), **ids,
        "team": st.get("team") or info.get("team", ""), "status": st.get("status") or info.get("status", ""),
        "age": _age_now(info.get("birth", "")),
        "preseason_ppg": round(pre_ppg, 2), "preseason_games": round(pre_share * season_games(season), 1),
        "games_played": played, "points": round(pts, 1), "ppg": round(ppg, 2), "games_left": round(left, 1),
        "future_ppg": round(blend_ppg(pre_ppg, pts, played, FUTURE_PRIOR_GAMES), 2),
        "rest_of_season": round(ppg * left, 1),
    }


def blend_share(preseason: float, played: int, weeks: int, prior_weeks: float = PRIOR_WEEKS) -> float:
    """Share of games he'll play, pulled from the preseason estimate toward the share played so far."""
    if prior_weeks + weeks == 0:
        return preseason
    return (preseason * prior_weeks + played) / (prior_weeks + weeks)


def _age_now(birth: str) -> float | None:
    try:
        y, m, d = (int(x) for x in birth[:10].split("-"))
    except (ValueError, AttributeError):
        return None
    return round((date.today() - date(y, m, d)).days / 365.25, 1)


def projections(rec: float, cache: DiskCache, season: int | None = None) -> list[dict]:
    """Cached for a day: training takes a few seconds and the data changes weekly."""
    season = season or current_season()
    return cache.get_or_fetch(f"model-projections-v7-{season}-rec{rec}", lambda: project(season, rec, cache), max_age=DAILY)
