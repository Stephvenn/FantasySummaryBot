"""Sleeper adapter. Sleeper's API is public and read-only: no auth needed.

Docs: https://docs.sleeper.com
"""

from __future__ import annotations

import json
import re
import threading
import time
from functools import cached_property
from pathlib import Path
from typing import Any, Callable

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ..models import Draft, DraftPick, LeagueInfo, Matchup, PlayerLine, Side, Team, Transaction

BASE = "https://api.sleeper.app/v1"
PLAYERS_MAX_AGE = 20 * 3600  # Sleeper asks that the players dump be fetched at most once a day
MIN_INTERVAL = 0.1  # <= 600 calls/min, well under Sleeper's documented 1000/min limit

_session = requests.Session()
_session.headers["User-Agent"] = "FantasySummaryBot (+https://github.com/Stephvenn/FantasySummaryBot)"
_session.mount(
    "https://",
    HTTPAdapter(
        max_retries=Retry(
            total=4,
            backoff_factor=2,  # 2s, 4s, 8s, ...
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=("GET",),
            respect_retry_after_header=True,
        )
    ),
)
_lock = threading.Lock()
_last_call = 0.0


def _http_get(path: str) -> Any:
    global _last_call
    with _lock:
        wait = _last_call + MIN_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()
    r = _session.get(BASE + path, timeout=30)
    r.raise_for_status()
    return r.json()


class SleeperProvider:
    def __init__(
        self,
        league_id: str,
        cache_dir: str | Path = ".cache",
        get: Callable[[str], Any] = _http_get,
    ):
        if not re.fullmatch(r"\d{1,25}", str(league_id)):
            raise ValueError(f"Sleeper league_id should be all digits, got {league_id!r}")
        self.league_id = league_id
        self.cache_dir = Path(cache_dir)
        self._get = get
        self._matchup_cache: dict[int, list[dict]] = {}

    # --- raw data -----------------------------------------------------------------

    @cached_property
    def _league(self) -> dict:
        return self._get(f"/league/{self.league_id}")

    @cached_property
    def _sport(self) -> str:
        sport = str(self._league.get("sport") or "nfl").lower()
        # Used in URLs and a cache filename, so never trust it blindly.
        return sport if re.fullmatch(r"[a-z]{2,10}", sport) else "nfl"

    @cached_property
    def _state(self) -> dict:
        try:
            return self._get(f"/state/{self._sport}") or {}
        except requests.RequestException:
            return {}

    @cached_property
    def _users(self) -> dict[str, dict]:
        return {u["user_id"]: u for u in self._get(f"/league/{self.league_id}/users")}

    @cached_property
    def _rosters(self) -> list[dict]:
        return self._get(f"/league/{self.league_id}/rosters")

    @cached_property
    def _players(self) -> dict[str, dict]:
        path = self.cache_dir / f"sleeper_players_{self._sport}.json"
        # Age is stored inside the file: CI cache restores don't reliably keep file mtimes.
        try:
            cached = json.loads(path.read_text())
            if time.time() - cached["fetched_at"] < PLAYERS_MAX_AGE:
                return cached["players"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
        data = self._get(f"/players/{self._sport}")
        # Keep only the fields we use; the full dump is several MB.
        slim = {
            pid: {
                "name": p.get("full_name")
                or f"{p.get('first_name', '')} {p.get('last_name', '')}".strip()
                or pid,
                "position": p.get("position") or "",
                "team": p.get("team") or "",
                "injury_status": p.get("injury_status"),
            }
            for pid, p in data.items()
        }
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"fetched_at": time.time(), "players": slim}))
        return slim

    def _matchups_raw(self, week: int) -> list[dict]:
        if week not in self._matchup_cache:
            self._matchup_cache[week] = self._get(f"/league/{self.league_id}/matchups/{week}") or []
        return self._matchup_cache[week]

    # --- Provider interface ------------------------------------------------------

    def info(self) -> LeagueInfo:
        return self._info

    @cached_property
    def _info(self) -> LeagueInfo:
        lg = self._league
        settings = lg.get("settings", {})
        playoff_start = settings.get("playoff_week_start") or 15
        week = settings.get("leg") or self._state.get("week") or 1
        return LeagueInfo(
            name=lg.get("name", "League"),
            platform="sleeper",
            sport=self._sport,
            season=int(lg.get("season", 0)),
            current_week=int(week),
            reg_season_weeks=int(playoff_start) - 1,
            playoff_teams=int(settings.get("playoff_teams", 6)),
            scoring="points",
            in_season=lg.get("status") in ("in_season", "post_season"),
            faab=settings.get("waiver_type") == 2,
            median_wins=bool(settings.get("league_average_match")),
        )

    def teams(self) -> list[Team]:
        teams = []
        for r in self._rosters:
            user = self._users.get(r.get("owner_id") or "", {})
            s = r.get("settings", {})
            owner = user.get("display_name", f"Team {r['roster_id']}")
            teams.append(
                Team(
                    id=str(r["roster_id"]),
                    name=(user.get("metadata") or {}).get("team_name") or owner,
                    owner=owner,
                    wins=s.get("wins", 0),
                    losses=s.get("losses", 0),
                    ties=s.get("ties", 0),
                    points_for=s.get("fpts", 0) + s.get("fpts_decimal", 0) / 100,
                    points_against=s.get("fpts_against", 0) + s.get("fpts_against_decimal", 0) / 100,
                )
            )
        return teams

    def _pair(self, week: int, raw: list[dict], with_lineups: bool) -> list[Matchup]:
        info = self.info()
        groups: dict[Any, list[dict]] = {}
        for entry in raw:
            if entry.get("matchup_id") is None:
                continue  # bye or eliminated from playoffs
            groups.setdefault(entry["matchup_id"], []).append(entry)
        matchups = []
        for _, entries in sorted(groups.items()):
            sides = [self._side(e, with_lineups) for e in entries]
            matchups.append(
                Matchup(
                    week=week,
                    home=sides[0],
                    away=sides[1] if len(sides) > 1 else None,
                    is_playoff=week > info.reg_season_weeks,
                )
            )
        return matchups

    def _side(self, entry: dict, with_lineups: bool) -> Side:
        side = Side(team_id=str(entry["roster_id"]), score=float(entry.get("points") or 0))
        if not with_lineups:
            return side
        starters = [p for p in entry.get("starters") or [] if p and p != "0"]
        points = entry.get("players_points") or {}
        for pid in starters + [p for p in entry.get("players") or [] if p not in starters]:
            meta = self._players.get(pid, {"name": pid, "position": "", "team": ""})
            side.lineup.append(
                PlayerLine(
                    name=meta["name"],
                    position=meta["position"],
                    pro_team=meta["team"],
                    points=float(points.get(pid, 0) or 0),
                    injury_status=meta.get("injury_status"),
                    starter=pid in starters,
                )
            )
        return side

    def schedule(self) -> list[Matchup]:
        info = self.info()
        out = []
        for week in range(1, info.reg_season_weeks + 1):
            out.extend(self._pair(week, self._matchups_raw(week), with_lineups=False))
        return out

    def matchups(self, week: int) -> list[Matchup]:
        return self._pair(week, self._matchups_raw(week), with_lineups=True)

    def transactions(self, week: int) -> list[Transaction]:
        out = []
        for t in self._get(f"/league/{self.league_id}/transactions/{week}") or []:
            if t.get("status") != "complete":
                continue
            name = lambda pid: self._players.get(pid, {}).get("name", pid)  # noqa: E731
            out.append(
                Transaction(
                    kind=t.get("type", "unknown"),
                    team_ids=[str(r) for r in t.get("roster_ids") or []],
                    adds=[(name(p), str(r)) for p, r in (t.get("adds") or {}).items()],
                    drops=[(name(p), str(r)) for p, r in (t.get("drops") or {}).items()],
                    bid=(t.get("settings") or {}).get("waiver_bid"),
                )
            )
        return out

    def draft(self) -> Draft | None:
        drafts = [d for d in self._get(f"/league/{self.league_id}/drafts") or [] if d.get("status") == "complete"]
        if not drafts:
            return None
        d = drafts[0]
        teams_n = (d.get("settings") or {}).get("teams") or len(self._rosters) or 1
        out = Draft(kind=d.get("type", "snake"))
        for p in sorted(self._get(f"/draft/{d['draft_id']}/picks") or [], key=lambda p: p["pick_no"]):
            meta = p.get("metadata") or {}
            name = f"{meta.get('first_name', '')} {meta.get('last_name', '')}".strip()
            amount = meta.get("amount")
            out.picks.append(
                DraftPick(
                    overall=p["pick_no"],
                    round=p.get("round") or (p["pick_no"] - 1) // teams_n + 1,
                    pick=(p["pick_no"] - 1) % teams_n + 1,
                    team_id=str(p.get("roster_id")),
                    player=name or self._players.get(p.get("player_id"), {}).get("name", p.get("player_id")),
                    position=meta.get("position", ""),
                    pro_team=meta.get("team", ""),
                    price=int(amount) if amount else None,
                    keeper=bool(p.get("is_keeper")),
                )
            )
        return out
