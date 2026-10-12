"""Sleeper adapter. Sleeper's API is public and read-only: no auth needed.

Docs: https://docs.sleeper.com
"""

from __future__ import annotations

import re
from functools import cached_property
from pathlib import Path
from typing import Any, Callable

import requests

from ..models import Draft, DraftPick, LeagueInfo, Matchup, PlayerLine, Side, Team, Transaction
from ..net import client
from .base import CachingMixin

BASE = "https://api.sleeper.app/v1"
PLAYERS_MAX_AGE = 20 * 3600  # Sleeper asks that the players dump be fetched at most once a day


def _http_get(path: str) -> Any:
    return client("sleeper").get_json(BASE + path)


class SleeperProvider(CachingMixin):
    platform = "sleeper"

    def __init__(
        self,
        league_id: str,
        cache_dir: str | Path = ".cache",
        get: Callable[[str], Any] = _http_get,
    ):
        if not re.fullmatch(r"\d{1,25}", str(league_id)):
            raise ValueError(f"Sleeper league_id should be all digits, got {league_id!r}")
        self.league_id = str(league_id)
        self._get = get
        self._init_cache(cache_dir)
        self._matchup_memo: dict[int, list[dict]] = {}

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
        """Slimmed players dump (the full one is several MB), shared by all Sleeper leagues of a sport."""

        def fetch() -> dict:
            return {
                pid: {
                    "name": p.get("full_name") or f"{p.get('first_name', '')} {p.get('last_name', '')}".strip() or pid,
                    "position": p.get("position") or "",
                    "team": p.get("team") or "",
                    "injury_status": p.get("injury_status"),
                }
                for pid, p in self._get(f"/players/{self._sport}").items()
            }

        return self.cache.get_or_fetch(f"sleeper-players-{self._sport}", fetch, max_age=PLAYERS_MAX_AGE, service="sleeper")

    def _player(self, pid: str) -> dict:
        return self._players.get(pid) or {"name": pid, "position": "", "team": "", "injury_status": None}

    def _matchups_raw(self, week: int) -> list[dict]:
        if week not in self._matchup_memo:
            self._matchup_memo[week] = self.cached_week(
                "matchups-raw", week, lambda: self._get(f"/league/{self.league_id}/matchups/{week}") or []
            )
        return self._matchup_memo[week]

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
            meta = self._player(pid)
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

    def _fetch_period(self, leg: int) -> list[Transaction]:
        out = []
        name = lambda pid: self._player(pid)["name"]  # noqa: E731
        team_names = {t.id: t.name for t in self.teams()}
        for t in self._get(f"/league/{self.league_id}/transactions/{leg}") or []:
            if t.get("status") != "complete":
                continue
            picks = [
                (f"{dp['season']} round {dp['round']} pick (originally {team_names.get(str(dp.get('roster_id')), '?')})", str(dp["owner_id"]))
                for dp in t.get("draft_picks") or []
            ]
            out.append(
                Transaction(
                    kind=t.get("type", "unknown"),
                    team_ids=[str(r) for r in t.get("roster_ids") or []],
                    adds=[(name(p), str(r)) for p, r in (t.get("adds") or {}).items()],
                    drops=[(name(p), str(r)) for p, r in (t.get("drops") or {}).items()],
                    bid=(t.get("settings") or {}).get("waiver_bid"),
                    picks=picks,
                    timestamp=t.get("status_updated") or t.get("created"),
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
                    player=name or self._player(p.get("player_id"))["name"],
                    position=meta.get("position", ""),
                    pro_team=meta.get("team", ""),
                    price=int(amount) if amount else None,
                    keeper=bool(p.get("is_keeper")),
                )
            )
        return out
