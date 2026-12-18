"""Sleeper adapter."""

from __future__ import annotations

import re
from functools import cached_property
from pathlib import Path
from typing import Any, Callable

import requests

from ..models import Draft, DraftBoard, DraftPick, FuturePick, LeagueInfo, RosterPlayer, Matchup, PlayerLine, Seeding, Side, Team, Transaction
from ..net import DiskCache, client
from ..weeks import nfl_games_over
from .base import CachingMixin

BASE = "https://api.sleeper.app/v1"
BENCH_SLOTS = {"BN", "IR", "TAXI"}
PLAYERS_MAX_AGE = 20 * 3600  # Sleeper asks that the players dump be fetched at most once a day
PROJECTIONS_MAX_AGE = 6 * 3600


def _http_get(path: str) -> Any:
    return client("sleeper").get_json(BASE + path)


def _pick_name(pick: dict) -> str:
    meta = pick.get("metadata") or {}
    return f"{meta.get('first_name', '')} {meta.get('last_name', '')}".strip()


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
        self.cache = DiskCache(cache_dir)
        self._projection_memo: dict[int, dict[str, float]] = {}


    @cached_property
    def _league(self) -> dict:
        return self._get(f"/league/{self.league_id}")

    def earlier_league_ids(self, limit: int = 20) -> list[str]:
        """The ids this league had in earlier seasons, newest first: Sleeper gives a renewed league a new id."""
        out, seen, league = [], {str(self.league_id)}, self._league
        while len(out) < limit and (prev := str((league or {}).get("previous_league_id") or "")) and prev != "0" and prev not in seen:
            out.append(prev)
            seen.add(prev)
            league = self._get(f"/league/{prev}")
        return out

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
                    "age": p.get("age"),
                }
                for pid, p in self._get(f"/players/{self._sport}").items()
            }

        return self.cache.get_or_fetch(f"sleeper-players-{self._sport}", fetch, max_age=PLAYERS_MAX_AGE, service="sleeper")

    def _player(self, pid: str) -> dict:
        return self._players.get(pid) or {"name": pid, "position": "", "team": "", "injury_status": None}

    def _projections(self, week: int) -> dict[str, float]:
        """Projected fantasy points for the week by Sleeper player id (team defenses by team code), scored with this league's PPR. NFL-wide data with nothing about any league in it, so it is cached the same way the players dump is."""
        if week not in self._projection_memo:
            info = self.info()

            def fetch() -> dict:
                raw = self._get(f"/projections/{self._sport}/regular/{info.season}/{week}") or {}
                slim = {pid: [float(s["pts_std"]), float(s.get("rec") or 0)] for pid, s in raw.items() if isinstance(s, dict) and s.get("pts_std") is not None}
                if not slim:
                    raise ValueError("no projections published for this week yet")
                return slim

            slim: dict = {}
            if self._sport == "nfl":
                try:
                    max_age = None if week < info.current_week else PROJECTIONS_MAX_AGE
                    slim = self.cache.get_or_fetch(f"sleeper-projections-{self._sport}-{info.season}-w{week}", fetch, max_age=max_age, service="sleeper")
                except Exception as e:
                    print(f"[sleeper projections] week {week} unavailable: {type(e).__name__}: {e}")
            self._projection_memo[week] = {pid: std + info.ppr * rec for pid, (std, rec) in slim.items()}
        return self._projection_memo[week]

    def _matchups_raw(self, week: int) -> list[dict]:
        return self.cached_week("matchups-raw", week, lambda: self._get(f"/league/{self.league_id}/matchups/{week}") or [])


    def info(self) -> LeagueInfo:
        return self._info

    @cached_property
    def _info(self) -> LeagueInfo:
        lg = self._league
        settings = lg.get("settings", {})
        playoff_start = settings.get("playoff_week_start") or 15
        week = settings.get("leg") or self._state.get("week") or 1
        slots = lg.get("roster_positions") or []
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
            dynasty=settings.get("type") == 2,  # Sleeper league types: 0 redraft, 1 keeper, 2 dynasty
            superflex="SUPER_FLEX" in slots or slots.count("QB") >= 2,
            ppr=float((lg.get("scoring_settings") or {}).get("rec", 1.0)),
            starter_slots=sum(s not in BENCH_SLOTS for s in slots) or 9,
            lineup=tuple(s for s in slots if s not in BENCH_SLOTS),
            roster_size=sum(s not in ("IR", "TAXI") for s in slots),
            final_week=self._final_week(int(playoff_start), int(settings.get("playoff_teams", 6)), settings.get("playoff_round_type") or 0),
            faab_budget=int(settings.get("waiver_budget") or 0) if settings.get("waiver_type") == 2 else 0,
            seeding=self._seeding(settings),
        )

    def _seeding(self, settings: dict) -> Seeding:
        """Sleeper seeds by record, then points for, then points against, with each division's winner ahead of the rest."""
        rule = Seeding(("points_for", "points_against"))
        if settings.get("playoff_seed_type"):
            print(f"[seeding] Sleeper playoff_seed_type {settings['playoff_seed_type']!r} isn't modelled: seeding by record, then points")
        if int(settings.get("divisions") or 0) < 2:
            return rule
        divisions = {str(r["roster_id"]): (r.get("settings") or {}).get("division") for r in self._rosters}
        if None in divisions.values():
            print("[seeding] some Sleeper rosters have no division: seeding the whole league together")
            return rule
        return Seeding(rule.tiebreaks, {t: str(d) for t, d in divisions.items()})

    @staticmethod
    def _final_week(start: int, playoff_teams: int, round_type: int) -> int:
        """Sleeper playoff_round_type: 0 one week per round, 1 two-week final, 2 two weeks per round."""
        rounds = max(1, (playoff_teams - 1).bit_length())
        weeks = rounds + 1 if round_type == 1 else rounds * 2 if round_type == 2 else rounds
        return start + weeks - 1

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

    def _pair(self, week: int, with_lineups: bool) -> list[Matchup]:
        info = self.info()
        groups: dict[Any, list[dict]] = {}
        for entry in self._matchups_raw(week):
            if entry.get("matchup_id") is None:
                continue
            groups.setdefault(entry["matchup_id"], []).append(entry)
        matchups = []
        for _, entries in sorted(groups.items()):
            sides = [self._side(e, with_lineups, week) for e in entries]
            matchups.append(
                Matchup(
                    week=week,
                    home=sides[0],
                    away=sides[1] if len(sides) > 1 else None,
                    is_playoff=week > info.reg_season_weeks,
                    final=nfl_games_over(info.season, week) if self._sport == "nfl"
                    else week < info.current_week or self._league.get("status") == "complete",
                )
            )
        return matchups

    def _side(self, entry: dict, with_lineups: bool, week: int) -> Side:
        side = Side(team_id=str(entry["roster_id"]), score=float(entry.get("points") or 0))
        if not with_lineups:
            return side
        projections = self._projections(week)
        raw_starters = entry.get("starters") or []
        slot_of = dict(zip(raw_starters, self.info().lineup)) if len(raw_starters) == len(self.info().lineup) else {}
        starters = [p for p in raw_starters if p and p != "0"]
        points = entry.get("players_points") or {}
        for pid in starters + [p for p in entry.get("players") or [] if p not in starters]:
            meta = self._player(pid)
            side.lineup.append(
                PlayerLine(
                    name=meta["name"],
                    position=meta["position"],
                    pro_team=meta["team"],
                    points=float(points.get(pid, 0) or 0),
                    projected=round(projections[pid], 2) if pid in projections else None,
                    injury_status=meta.get("injury_status"),
                    starter=pid in starters,
                    slot=slot_of.get(pid, "") if pid in starters else "",
                )
            )
        if projections:
            side.projected = round(sum(p.projected or 0 for p in side.lineup if p.starter), 1)
        return side

    def schedule(self) -> list[Matchup]:
        info = self.info()
        out = []
        for week in range(1, info.last_week + 1):
            out.extend(self._pair(week, with_lineups=False))
        return out

    def matchups(self, week: int) -> list[Matchup]:
        return self._pair(week, with_lineups=True)

    def lineups(self, week: int) -> dict[str, Side]:
        return {str(e["roster_id"]): self._side(e, True, week) for e in self._matchups_raw(week)}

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
        out = Draft(kind=d.get("type", "snake"), rounds=int((d.get("settings") or {}).get("rounds") or 0))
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

    def champion(self) -> str | None:
        for game in self._get(f"/league/{self.league_id}/winners_bracket") or []:
            if game.get("p") == 1 and game.get("w"):  # p=1 is the championship game
                return str(game["w"])
        return None

    def faab_left(self) -> dict[str, int]:
        budget = self.info().faab_budget
        if not budget:
            return {}
        return {str(r["roster_id"]): budget - int((r.get("settings") or {}).get("waiver_budget_used") or 0) for r in self._rosters}

    def trending_adds(self, hours: int = 48, limit: int = 25) -> list[tuple[str, int]]:
        """Players being added most across all Sleeper leagues: (player id, adds)."""
        rows = self._get(f"/players/{self._sport}/trending/add?lookback_hours={int(hours)}&limit={int(limit)}") or []
        return [(str(r["player_id"]), int(r.get("count") or 0)) for r in rows]

    def upcoming_draft(self) -> DraftBoard | None:
        drafts = [d for d in self._get(f"/league/{self.league_id}/drafts") or [] if d.get("status") != "complete"]
        if not drafts:
            return None
        d = self._get(f"/draft/{drafts[0]['draft_id']}")
        settings = d.get("settings") or {}
        slots = {str(rid): int(slot) for slot, rid in (d.get("slot_to_roster_id") or {}).items() if rid}
        picks = self._get(f"/draft/{d['draft_id']}/picks") or [] if d.get("status") != "pre_draft" else []
        return DraftBoard(
            kind=d.get("type", "snake"),
            teams=int(settings.get("teams") or len(self._rosters)),
            rounds=int(settings.get("rounds") or 15),
            reversal_round=int(settings.get("reversal_round") or 0),
            slot_by_team=slots,
            picks=[(p["pick_no"], str(p.get("roster_id")), str(p.get("player_id"))) for p in picks],
            status=d.get("status", "pre_draft"),
            players={str(p["player_id"]): (_pick_name(p), (p.get("metadata") or {}).get("position", "")) for p in picks if p.get("player_id")},
        )

    def rosters(self) -> dict[str, list[RosterPlayer]]:
        out = {}
        for r in self._rosters:
            ids = dict.fromkeys((r.get("players") or []) + (r.get("taxi") or []) + (r.get("reserve") or []))
            out[str(r["roster_id"])] = [
                RosterPlayer(platform_id=pid, name=self._player(pid)["name"], position=self._player(pid)["position"], age=self._player(pid).get("age"))
                for pid in ids
            ]
        return out

    def future_picks(self) -> dict[str, list[FuturePick]]:
        """Each team's own picks for the next 3 rookie drafts, adjusted for every traded pick."""
        settings = self._league.get("settings", {})
        rounds = int(settings.get("draft_rounds") or 4)
        # After the offseason renewal the league is in its new season, and that season's rookie draft is still to come.
        first = self.info().season + (0 if self._league.get("status") in ("pre_draft", "drafting") else 1)
        owner = {
            (season, rnd, str(r["roster_id"])): str(r["roster_id"])
            for season in range(first, first + 3)
            for rnd in range(1, rounds + 1)
            for r in self._rosters
        }
        for t in self._get(f"/league/{self.league_id}/traded_picks") or []:
            key = (int(t["season"]), int(t["round"]), str(t["roster_id"]))
            if key in owner and t.get("owner_id") is not None:
                owner[key] = str(t["owner_id"])
        out: dict[str, list[FuturePick]] = {}
        for (season, rnd, original), holder in sorted(owner.items()):
            out.setdefault(holder, []).append(FuturePick(season=season, round=rnd, original_team_id=original))
        return out
