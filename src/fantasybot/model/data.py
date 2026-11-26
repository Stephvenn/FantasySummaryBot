"""nflverse data (free, https://github.com/nflverse/nflverse-data): weekly player stats, week-1
rosters, preseason depth charts and the schedule. Each file is downloaded once, slimmed to what
the model uses and cached on disk; finished seasons never change, so they're kept forever."""

from __future__ import annotations

import csv
import gzip
import io
from datetime import date

from ..net import DiskCache, client

BASE = "https://github.com/nflverse/nflverse-data/releases/download"
POSITIONS = {"QB", "RB", "WR", "TE"}
CURRENT_MAX_AGE = 20 * 3600  # this season's files change weekly
STAT_FIELDS = ("receptions", "fantasy_points")  # all the model uses
# One code per franchise across every file and era: older roster files use their own codes
# (ARZ, BLT, ...), and relocated teams keep their identity (a move isn't a "team change").
TEAM_CODES = {"ARZ": "ARI", "BLT": "BAL", "CLV": "CLE", "HST": "HOU", "SL": "LA", "STL": "LA", "LAR": "LA",
              "OAK": "LV", "SD": "LAC", "JAC": "JAX"}


def team_code(code: str) -> str:
    return TEAM_CODES.get(code, code)


def _rows(path: str) -> list[dict]:
    """A CSV release file; the gzipped copy (about a tenth the size) when there is one and it's intact."""
    http = client("nflverse")
    r = http.get(f"{BASE}/{path}.gz")
    raw = None
    if r.status_code == 200:
        try:
            raw = gzip.decompress(r.content)
        except (EOFError, OSError):  # truncated download: take the plain file instead
            raw = None
    if raw is None:
        r = http.get(f"{BASE}/{path}")
        r.raise_for_status()
        raw = r.content
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))


def _num(x: str) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _max_age(season: int) -> float | None:
    return CURRENT_MAX_AGE if season >= date.today().year - (0 if date.today().month >= 3 else 1) else None


def weekly_stats(season: int, cache: DiskCache) -> list[dict]:
    """Regular-season player-weeks for offensive players, and for anyone else who scored fantasy
    points (a player listed at cornerback who also caught passes still scored them)."""
    def fetch() -> list[dict]:
        out = []
        for r in _rows(f"stats_player/stats_player_week_{season}.csv"):
            pos = "RB" if r["position"] == "FB" else r["position"]
            stats = {k: _num(r.get(k)) for k in STAT_FIELDS}
            if r["season_type"] != "REG" or (pos not in POSITIONS and not any(stats.values())):
                continue
            out.append({"id": r["player_id"], "pos": pos, "week": int(r["week"]), "team": team_code(r["team"]), **stats})
        return out
    return cache.get_or_fetch(f"nflverse-stats-v5-{season}", fetch, max_age=_max_age(season), service="nflverse")


def week1_rosters(season: int, cache: DiskCache) -> dict[str, dict]:
    """Each player's team and roster status going into the season, plus bio and draft info, by player id.

    The status is NFL's code for his first week: ACT (active), RES (injured reserve), PUP, SUS, CUT,
    DEV (practice squad) and so on. A player who joined a roster only after his team's first game
    was a free agent going into the season: his status is "FA" and his team is left blank, since
    where he signed later wasn't known yet."""
    def fetch() -> dict[str, dict]:
        rows = [r for r in _rows(f"weekly_rosters/roster_weekly_{season}.csv")
                if r["gsis_id"] and r["position"] in POSITIONS | {"FB"} and r.get("game_type", "REG") == "REG"]
        for r in rows:
            r["team"] = team_code(r["team"])
        opener: dict[str, int] = {}  # each team's first week (later than 1 after a postponed opener)
        for r in rows:
            opener[r["team"]] = min(opener.get(r["team"], 99), int(_num(r["week"])))
        out: dict[str, dict] = {}
        for r in rows:
            pid, week = r["gsis_id"], int(_num(r["week"]))
            if pid in out and out[pid]["week"] <= week:
                continue
            late = week > opener[r["team"]]
            out[pid] = {"team": "" if late else r["team"], "week": week, "status": "FA" if late else r["status"],
                        "pos": "RB" if r["position"] == "FB" else r["position"], "name": r["full_name"], "birth": r["birth_date"],
                        "draft_pick": int(_num(r["draft_number"])) or None, "years_exp": int(_num(r["years_exp"])),
                        "rookie_year": int(_num(r["rookie_year"]) or _num(r["entry_year"])) or None,
                        "sleeper_id": r["sleeper_id"] or None, "espn_id": r["espn_id"] or None}
        return out
    return cache.get_or_fetch(f"nflverse-rosters-v4-{season}", fetch, max_age=_max_age(season), service="nflverse")


def games(cache: DiskCache) -> list[dict]:
    """Every game: teams, date and kickoff time (US Eastern), and Vegas spread and total."""
    def fetch() -> list[dict]:
        keep = ("season", "game_type", "week", "gameday", "gametime", "away_team", "home_team", "spread_line", "total_line")
        rows = [{k: r[k] for k in keep} for r in _rows("schedules/games.csv")]
        for r in rows:
            r["home_team"], r["away_team"] = team_code(r["home_team"]), team_code(r["away_team"])
        return rows
    return cache.get_or_fetch("nflverse-games-v5", fetch, max_age=CURRENT_MAX_AGE, service="nflverse")


def depth_chart(season: int, kickoff: str, cache: DiskCache) -> dict[str, int]:
    """Each offensive player's spot on his team's depth chart going into the season (1 = starter),
    by player id. Older seasons have a week-1 chart; newer ones dated snapshots, so the last
    snapshot on or before the first game (`kickoff`, YYYY-MM-DD) is used, and none at all if there
    isn't one: a later snapshot would leak the season."""
    if season < 2001:
        return {}

    def fetch() -> dict[str, int]:
        rows = _rows(f"depth_charts/depth_charts_{season}.csv")
        out: dict[str, int] = {}
        if rows and "dt" in rows[0]:  # snapshot format
            before = sorted({r["dt"][:10] for r in rows if r["dt"][:10] <= kickoff})
            if not before:
                return out
            day = before[-1]
            for r in rows:
                if r["dt"][:10] == day and r["gsis_id"] and r["pos_abb"] in ("QB", "RB", "WR", "TE", "FB", "LWR", "RWR", "SWR", "SLWR", "HB"):
                    out[r["gsis_id"]] = min(out.get(r["gsis_id"], 9), int(_num(r["pos_rank"]) or 9))
            return out
        weeks = sorted({int(_num(r["week"])) for r in rows if r["game_type"] == "REG"}) or [0]
        for r in rows:
            if int(_num(r["week"])) == weeks[0] and r["gsis_id"] and r.get("formation", "Offense") == "Offense":
                out[r["gsis_id"]] = min(out.get(r["gsis_id"], 9), int(_num(r["depth_team"]) or 9))
        return out
    return cache.get_or_fetch(f"nflverse-depth-v2-{season}", fetch, max_age=_max_age(season), service="nflverse")


def latest_status(season: int, cache: DiskCache) -> dict[str, dict]:
    """Each player's most recent roster week this season: team and status (ACT, RES, CUT, ...), by player id."""
    def fetch() -> dict[str, dict]:
        out: dict[str, dict] = {}
        for r in _rows(f"weekly_rosters/roster_weekly_{season}.csv"):
            if not r["gsis_id"] or r["position"] not in POSITIONS | {"FB"} or r.get("game_type", "REG") != "REG":
                continue
            week = int(_num(r["week"]))
            if r["gsis_id"] not in out or out[r["gsis_id"]]["week"] <= week:
                out[r["gsis_id"]] = {"week": week, "team": team_code(r["team"]), "status": r["status"]}
        return out
    return cache.get_or_fetch(f"nflverse-status-{season}", fetch, max_age=_max_age(season), service="nflverse")
