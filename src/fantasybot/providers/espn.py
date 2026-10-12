"""ESPN adapter, built on the community `espn-api` package (ESPN has no official API).

Public leagues need only the league id. Private leagues also need the `espn_s2`
and `SWID` cookies from a logged-in browser session.
"""

from __future__ import annotations

import importlib
import time
from functools import cached_property

from ..models import Draft, DraftPick, LeagueInfo, Matchup, PlayerLine, Side, Team, Transaction

ESPN_SPORT_MODULES = {
    "nfl": "football",
    "nba": "basketball",
    "wnba": "wbasketball",
    "mlb": "baseball",
    "nhl": "hockey",
}
BENCH_SLOTS = {"BE", "IR", "Bench"}
HEALTHY = {None, "", "ACTIVE", "NORMAL"}


class EspnProvider:
    def __init__(
        self,
        league_id: str,
        sport: str,
        season: int,
        espn_s2: str | None = None,
        swid: str | None = None,
        league=None,  # inject a pre-built league object (used in tests)
    ):
        self.sport = sport
        if league is None:
            module = importlib.import_module(f"espn_api.{ESPN_SPORT_MODULES[sport]}")
            league = module.League(
                league_id=int(league_id), year=season, espn_s2=espn_s2, swid=swid
            )
        self.league = league

    @property
    def _is_football(self) -> bool:
        return self.sport == "nfl"

    @cached_property
    def _raw_schedule(self) -> list[dict]:
        data = self.league.espn_request.league_get(params={"view": "mMatchupScore"})
        return data.get("schedule", [])

    @cached_property
    def _info(self) -> LeagueInfo:
        lg, st = self.league, self.league.settings
        scoring_type = (st.scoring_type or "").upper()
        week = lg.current_week if self._is_football else lg.currentMatchupPeriod
        return LeagueInfo(
            name=st.name,
            platform="espn",
            sport=self.sport,
            season=lg.year,
            current_week=int(week),
            reg_season_weeks=int(st.reg_season_count),
            playoff_teams=int(st.playoff_team_count),
            scoring="categories" if ("CATEGOR" in scoring_type or "ROTO" in scoring_type) else "points",
            in_season=lg.scoringPeriodId <= lg.finalScoringPeriod,
            faab=bool(getattr(st, "faab", False)),
            median_wins=bool(getattr(st, "median_scoring", False)),
        )

    def info(self) -> LeagueInfo:
        return self._info

    def teams(self) -> list[Team]:
        out = []
        for t in self.league.teams:
            owner = ""
            if t.owners:
                o = t.owners[0]
                owner = (
                    f"{o.get('firstName', '')} {o.get('lastName', '')}".strip()
                    or o.get("displayName", "")
                )
            out.append(
                Team(
                    id=str(t.team_id),
                    name=t.team_name,
                    owner=owner,
                    wins=t.wins,
                    losses=t.losses,
                    ties=t.ties,
                    points_for=float(t.points_for),
                    points_against=float(t.points_against),
                )
            )
        return out

    def _score(self, side: dict) -> float:
        if self._info.scoring == "categories":
            return float((side.get("cumulativeScore") or {}).get("wins", 0))
        return float(side.get("totalPoints") or 0)

    def schedule(self) -> list[Matchup]:
        out = []
        for m in self._raw_schedule:
            home = m.get("home") or {}
            away = m.get("away")
            out.append(
                Matchup(
                    week=m["matchupPeriodId"],
                    home=Side(team_id=str(home.get("teamId")), score=self._score(home)),
                    away=Side(team_id=str(away.get("teamId")), score=self._score(away)) if away else None,
                    is_playoff=m.get("playoffTierType", "NONE") != "NONE",
                )
            )
        return out

    def matchups(self, week: int) -> list[Matchup]:
        if self._info.scoring == "categories":
            return [m for m in self.schedule() if m.week == week]
        try:
            if self._is_football:
                boxes = self.league.box_scores(week)
            else:
                boxes = self.league.box_scores(matchup_period=week)
        except Exception:
            # Box scores fail for old seasons / some private settings; fall back to scores only.
            return [m for m in self.schedule() if m.week == week]
        out = []
        for b in boxes:
            home = self._box_side(b.home_team, b.home_score, getattr(b, "home_projected", None), b.home_lineup)
            away = None
            if getattr(b.away_team, "team_id", None) is not None:
                away = self._box_side(b.away_team, b.away_score, getattr(b, "away_projected", None), b.away_lineup)
            if home is None:  # ESPN sometimes puts the bye team in the away slot
                home, away = away, None
            if home is None:
                continue
            out.append(Matchup(week=week, home=home, away=away, is_playoff=getattr(b, "is_playoff", False)))
        return out

    @staticmethod
    def _box_side(team, score, projected, lineup) -> Side | None:
        if getattr(team, "team_id", None) is None:
            return None
        return Side(
            team_id=str(team.team_id),
            score=float(score or 0),
            projected=float(projected) if projected is not None else None,
            lineup=[
                PlayerLine(
                    name=p.name,
                    position=getattr(p, "position", ""),
                    pro_team=getattr(p, "proTeam", ""),
                    points=float(getattr(p, "points", 0) or 0),
                    projected=getattr(p, "projected_points", None),
                    injury_status=None
                    if getattr(p, "injuryStatus", None) in HEALTHY
                    else p.injuryStatus,
                    starter=getattr(p, "slot_position", "") not in BENCH_SLOTS,
                )
                for p in lineup or []
            ],
        )

    def _scoring_periods(self, week: int) -> list[int]:
        """A matchup 'week' spans several scoring periods (days) outside football."""
        if self._is_football:
            return [week]
        periods = self.league.settings.matchup_periods or {}
        return list(periods.get(str(week)) or periods.get(week) or [week])

    def transactions(self, week: int) -> list[Transaction]:
        names = self._player_names
        out = []
        try:
            raw = [
                t
                for sp in self._scoring_periods(week)
                for t in self.league.transactions(
                    scoring_period=sp, types={"FREEAGENT", "WAIVER", "TRADE_ACCEPT"}
                )
            ]
        except Exception:
            return self._recent_activity_fallback()
        for t in raw:
            if getattr(t, "status", "EXECUTED") != "EXECUTED":
                continue
            kind = {"WAIVER": "waiver", "TRADE_ACCEPT": "trade"}.get(t.type, "free_agent")
            tx = Transaction(kind=kind, team_ids=[str(t.team_id)], bid=t.bid_amount or None)
            for item in t.items:
                pname = names.get(item.playerId) or str(item.player)
                if item.type in ("ADD", "TRADE") and item.to_team_id not in (None, -1):
                    tx.adds.append((pname, str(item.to_team_id)))
                if item.type in ("DROP", "TRADE") and item.from_team_id not in (None, -1):
                    tx.drops.append((pname, str(item.from_team_id)))
                for tid in (item.to_team_id, item.from_team_id):
                    if tid not in (None, -1) and str(tid) not in tx.team_ids:
                        tx.team_ids.append(str(tid))
            if tx.adds or tx.drops:
                out.append(tx)
        return out

    def _recent_activity_fallback(self) -> list[Transaction]:
        """Older/limited leagues: last 7 days of the activity feed."""
        try:
            activity = self.league.recent_activity(size=50)
        except Exception:
            return []
        cutoff_ms = (time.time() - 7 * 86400) * 1000
        out = []
        for a in activity:
            if a.date < cutoff_ms:
                continue
            tx = Transaction(kind="free_agent", team_ids=[])
            for team, action, player, *rest in a.actions:
                tid = str(getattr(team, "team_id", "")) if team else ""
                pname = getattr(player, "name", str(player))
                if tid and tid not in tx.team_ids:
                    tx.team_ids.append(tid)
                if "TRADE" in action:
                    tx.kind = "trade"
                if "WAIVER" in action and tx.kind != "trade":
                    tx.kind = "waiver"
                    tx.bid = rest[0] if rest and rest[0] else tx.bid
                if action in ("DROPPED", "TRADE_SENT"):
                    tx.drops.append((pname, tid))
                elif "ADDED" in action or action in ("TRADE_RECEIVED", "TRADED"):
                    tx.adds.append((pname, tid))
            if tx.adds or tx.drops:
                out.append(tx)
        return out

    @cached_property
    def _player_names(self) -> dict:
        return dict(getattr(self.league, "player_map", {}) or {})

    @cached_property
    def _rostered(self) -> dict:
        """playerId -> roster Player, used to look up positions for draft picks."""
        return {p.playerId: p for t in self.league.teams for p in t.roster}

    def draft(self) -> Draft | None:
        picks = getattr(self.league, "draft", None) or []
        if not picks:
            return None
        auction = any(p.bid_amount for p in picks)
        teams_n = len(self.league.teams) or 1
        out = Draft(kind="auction" if auction else "snake")
        for i, p in enumerate(picks, 1):
            rp = self._rostered.get(p.playerId)
            out.picks.append(
                DraftPick(
                    overall=i,
                    round=p.round_num or (i - 1) // teams_n + 1,
                    pick=p.round_pick or (i - 1) % teams_n + 1,
                    team_id=str(getattr(p.team, "team_id", "")),
                    player=p.playerName or self._player_names.get(p.playerId, str(p.playerId)),
                    position=getattr(rp, "position", ""),
                    pro_team=getattr(rp, "proTeam", ""),
                    price=p.bid_amount or None,
                    keeper=bool(p.keeper_status),
                )
            )
        return out
