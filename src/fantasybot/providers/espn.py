"""ESPN adapter, built on the community `espn-api` package (ESPN has no official API)."""

from __future__ import annotations

import importlib
import json
import sys
from dataclasses import asdict, replace
from functools import cached_property
from pathlib import Path
from types import SimpleNamespace

from ..models import Draft, DraftBoard, DraftPick, FuturePick, LeagueInfo, RosterPlayer, Matchup, PlayerLine, Seeding, Side, Team, Transaction
from ..net import DiskCache, client, log_unavailable, redact
from ..weeks import nfl_games_over
from .base import CachingMixin, PartialResult

ESPN_SPORT_MODULES = {
    "nfl": "football",
    "nba": "basketball",
    "wnba": "wbasketball",
    "mlb": "baseball",
    "nhl": "hockey",
}
BENCH_SLOTS = {"BE", "IR", "Bench"}
# ESPN's seeding tiebreak orders, as espn_api's League.standings_weekly applies them.
SEED_TIEBREAKS = {
    "TOTAL_POINTS_SCORED": ("points_for", "head_to_head", "division_record", "points_against"),
    "H2H_RECORD": ("head_to_head", "points_for", "division_record", "points_against"),
}
HEALTHY = {None, "", "ACTIVE", "NORMAL"}


def _route_espn_through_budget() -> None:
    """espn-api calls `requests.get` directly; send those through our throttled, budgeted client."""
    import espn_api.requests.espn_requests as espn_requests

    espn_requests.requests = SimpleNamespace(get=lambda *a, **kw: client("espn").get(*a, **kw))
    cls = espn_requests.EspnFantasyRequests
    if getattr(cls, "_kept", False):
        return
    cache = DiskCache()

    def kept(name: str, fetch, max_age: float):
        def get(self):
            if name not in self.__dict__:
                self.__dict__[name] = cache.get_or_fetch(f"espn-{name}-{self.ENDPOINT}-{self.league_id}", lambda: fetch(self), max_age=max_age, service="espn")
            return self.__dict__[name]
        return get

    draft = cls.get_league_draft

    def get_league_draft(self):
        key = f"espn-draft-{self.LEAGUE_ENDPOINT}"
        data = cache.get(key)
        if data is None:
            data = draft(self)
            if data.get("draftDetail", {}).get("drafted"):
                data = {"draftDetail": data["draftDetail"]}
                cache.put(key, data)
        return data

    cls.get_pro_schedule = kept("pro-schedule", cls.get_pro_schedule, 6 * 3600)
    cls.get_pro_players = kept("pro-players", cls.get_pro_players, 20 * 3600)
    cls.get_league_draft = get_league_draft
    cls._kept = True


def _team_id(raw) -> str | None:
    """ESPN uses None, 0 or -1 for 'no team' (free agents, waivers)."""
    try:
        return str(raw) if int(raw) > 0 else None
    except (TypeError, ValueError):
        return None


ESPN_BENCH_SLOT_IDS = {20, 21}
ESPN_SLOT_NAMES = {"RB/WR/TE": "FLEX", "OP": "SUPER_FLEX", "RB/WR": "WRRB_FLEX", "WR/TE": "REC_FLEX", "D/ST": "DEF"}


def _real_projection(value):
    """ESPN reports -1 when a player has no projection."""
    return value if value is not None and value >= 0 else None


def _injury(status):
    return None if status in HEALTHY else status


class EspnProvider(CachingMixin):
    platform = "espn"

    def __init__(
        self,
        league_id: str,
        sport: str,
        season: int,
        espn_s2: str | None = None,
        swid: str | None = None,
        league=None,
        cache_dir: str | Path = ".cache",
    ):
        self.sport = sport
        self.league_id = str(league_id)
        self.cache = DiskCache(cache_dir)
        if league is None:
            _route_espn_through_budget()
            module = importlib.import_module(f"espn_api.{ESPN_SPORT_MODULES[sport]}")
            league = module.League(league_id=int(league_id), year=season, espn_s2=espn_s2, swid=swid)
        self.league = league

    @property
    def _is_football(self) -> bool:
        return self.sport == "nfl"

    @property
    def _categories(self) -> bool:
        return self._info.scoring == "categories"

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
            final_week=max((int(k) for k in getattr(st, "matchup_periods", None) or {}), default=0) or max((m["matchupPeriodId"] for m in self._raw_schedule), default=0) if self._is_football else 0,
            faab_budget=int(getattr(st, "acquisition_budget", 0) or 0) if getattr(st, "faab", False) else 0,
            seeding=self._seeding(st),
            **self._lineup_format(st),
        )

    def _seeding(self, st) -> Seeding:
        """ESPN seeds by record, then the league's playoff seeding tiebreaker, with each division's winner ahead of the rest."""
        rule = getattr(st, "playoff_seed_tie_rule", None) or "TOTAL_POINTS_SCORED"
        if rule not in SEED_TIEBREAKS:
            print(f"[seeding] ESPN playoff seeding rule {rule!r} isn't modelled: seeding by record, then points for")
            return Seeding()
        divisions = {str(t.team_id): getattr(t, "division_id", None) for t in self.league.teams}
        if None in divisions.values() or len(set(divisions.values())) < 2:
            return Seeding(SEED_TIEBREAKS[rule])
        return Seeding(SEED_TIEBREAKS[rule], {t: str(d) for t, d in divisions.items()})

    @staticmethod
    def _lineup_format(st) -> dict:
        """Superflex, points per reception and lineup size, for consensus values (football only)."""
        slots = getattr(st, "position_slot_counts", None) or {}
        rec = [i.get("points", 0) for i in getattr(st, "scoring_format", None) or [] if i.get("id") == 53]
        if not slots:
            return {}
        return {
            "superflex": slots.get("OP", 0) > 0 or slots.get("QB", 0) > 1,
            "ppr": float(rec[0]) if rec else 0.0,
            "starter_slots": sum(n for pos, n in slots.items() if pos not in BENCH_SLOTS),
            "lineup": tuple(ESPN_SLOT_NAMES.get(pos, pos) for pos, n in slots.items() if pos not in BENCH_SLOTS for _ in range(n)),
            "roster_size": sum(n for pos, n in slots.items() if pos != "IR"),
        }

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
                    name=t.team_name.strip(),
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
        if self._categories:
            return float((side.get("cumulativeScore") or {}).get("wins", 0))
        # totalPoints only counts finished scoring periods; the live total includes today, like the box scores do
        return float(max(side.get("totalPointsLive") or 0, side.get("totalPoints") or 0))

    def lineups(self, week: int) -> dict[str, Side]:
        """Every team's lineup in football week `week`, whether or not ESPN gave it a matchup (a playoff bye has none)."""
        from espn_api.football.player import Player

        def fetch() -> dict[str, Side]:
            data = self.league.espn_request.league_get(params={"view": "mRoster", "scoringPeriodId": week})
            out = {}
            for t in data.get("teams", []):
                players = []
                for e in t.get("roster", {}).get("entries", []):
                    p = Player(e, self.league.year)
                    totals = {s.get("statSourceId"): s.get("appliedTotal", 0)
                              for s in e.get("playerPoolEntry", {}).get("player", {}).get("stats", [])
                              if s.get("scoringPeriodId") == week and s.get("statSplitTypeId") == 1}
                    players.append(PlayerLine(
                        name=p.name, position=p.position, pro_team=p.proTeam if p.proTeam != "None" else "",
                        points=float(totals.get(0) or 0), projected=round(x, 2) if (x := _real_projection(totals.get(1))) is not None else None,
                        injury_status=_injury(p.injuryStatus),
                        starter=e.get("lineupSlotId") not in ESPN_BENCH_SLOT_IDS,
                        slot=ESPN_SLOT_NAMES.get(p.lineupSlot, p.lineupSlot),
                    ))
                starters = [x for x in players if x.starter]
                out[str(t["id"])] = Side(team_id=str(t["id"]), score=round(sum(x.points for x in starters), 2), lineup=players,
                                         projected=round(sum(x.projected or 0 for x in starters), 1))
            return out
        return self.cached_week("lineups", week, fetch, lambda d: {k: asdict(v) for k, v in d.items()},
                                lambda raw: {k: Side.from_dict(v) for k, v in raw.items()})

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
                    final=self._games_over(self._last_nfl_week(m["matchupPeriodId"])) if self._is_football else (m.get("winner") or "UNDECIDED") != "UNDECIDED",
                )
            )
        return out

    def _scores_only(self, week: int) -> list[Matchup]:
        return [m for m in self.schedule() if m.week == week]

    def _last_nfl_week(self, period: int) -> int:
        """The last NFL week of a matchup period: the same number unless the league plays two-week playoff rounds."""
        weeks = (getattr(self.league.settings, "matchup_periods", None) or {}).get(str(period)) or [period]
        return max(int(w) for w in weeks)

    def _games_over(self, week: int) -> bool:
        return nfl_games_over(self.league.year, week)

    def matchups(self, week: int) -> list[Matchup]:
        if self._categories:
            return self._scores_only(week)
        if self._is_football and week > self.info().current_week:
            # espn-api quietly answers a future week with the current one's box scores; the schedule has the real pairings.
            return self._scores_only(week)
        games = self.cached_matchups(week, lambda: self._fetch_matchups(week))
        if self._is_football:
            over = self._games_over(week)
            games = [replace(m, final=over) for m in games]
        return games

    def _fetch_matchups(self, week: int) -> list[Matchup]:
        try:
            boxes = self.league.box_scores(week) if self._is_football else self.league.box_scores(matchup_period=week)
        except Exception as e:
            # Box scores fail for old seasons / some private settings; fall back to scores only.
            print(redact(f"[espn] week {week} box scores unavailable, using scores only: {type(e).__name__}: {e}"))
            raise PartialResult(self._scores_only(week)) from None
        week_final = all(m.final for m in self._scores_only(week)) if not self._is_football else self._games_over(week)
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
            out.append(Matchup(week=week, home=home, away=away, is_playoff=getattr(b, "is_playoff", False), final=week_final))
        return out

    @staticmethod
    def _box_side(team, score, projected, lineup) -> Side | None:
        if getattr(team, "team_id", None) is None:
            return None
        return Side(
            team_id=str(team.team_id),
            score=float(score or 0),
            projected=None if (x := _real_projection(projected)) is None else float(x),
            lineup=[
                PlayerLine(
                    name=p.name,
                    position=getattr(p, "position", ""),
                    pro_team=getattr(p, "proTeam", ""),
                    points=float(getattr(p, "points", 0) or 0),
                    projected=_real_projection(getattr(p, "projected_points", None)),
                    injury_status=_injury(getattr(p, "injuryStatus", None)),
                    starter=getattr(p, "slot_position", "") not in BENCH_SLOTS,
                    bye=bool(getattr(p, "on_bye_week", False)),
                    slot=ESPN_SLOT_NAMES.get(getattr(p, "slot_position", ""), getattr(p, "slot_position", "")),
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

    def _periods_around(self, week: int) -> list[int]:
        # ESPN may file a move under the period it takes effect, so look one either side.
        return [p for p in (week - 1, week, week + 1) if 1 <= p <= self.info().current_week]

    def _transactions(self, scoring_period: int) -> list:
        kwargs = dict(scoring_period=scoring_period, types={"FREEAGENT", "WAIVER", "TRADE_ACCEPT"}, fill_trade_items=True)
        try:
            # fill_trade_items: ESPN omits the players in trades between *other* teams unless asked.
            return self.league.transactions(**kwargs)
        except KeyError:
            request = self.league.espn_request
            original = request.league_get

            def complete_only(*args, **kw):
                data = original(*args, **kw)
                if isinstance(data, dict) and "transactions" in data:
                    data = {**data, "transactions": [t for t in data["transactions"] if "status" in t]}
                return data

            request.league_get = complete_only
            try:
                return self.league.transactions(**kwargs)
            finally:
                del request.league_get

    def _fetch_period(self, week: int) -> list[Transaction]:
        raw = []
        for sp in self._scoring_periods(week):
            try:
                raw += self._transactions(sp)
            except Exception as e:
                if "No transactions found" not in str(e):
                    self.fetch_failed = True
                print(redact(f"[espn] transactions for period {sp} unavailable: {type(e).__name__}: {e}"), file=sys.stderr)
        out = []
        for t in raw:
            if getattr(t, "status", "EXECUTED") != "EXECUTED":
                continue
            kind = {"WAIVER": "waiver", "TRADE_ACCEPT": "trade"}.get(t.type, "free_agent")
            tx = Transaction(kind=kind, team_ids=[str(t.team_id)], bid=t.bid_amount or None, timestamp=t.date)
            for item in t.items:
                pname = self._player_names.get(item.playerId) or str(item.player)
                to_id, from_id = _team_id(item.to_team_id), _team_id(item.from_team_id)
                if item.type in ("ADD", "TRADE") and to_id:
                    tx.adds.append((pname, to_id))
                if item.type in ("DROP", "TRADE") and from_id:
                    tx.drops.append((pname, from_id))
                tx.team_ids += [tid for tid in (to_id, from_id) if tid and tid not in tx.team_ids]
            if tx.adds or tx.drops:
                out.append(tx)
        return out + self._pending_trades(week)

    def _pending_trades(self, scoring_period: int) -> list[Transaction]:
        """Trades the other side has accepted that the league hasn't yet upheld or vetoed (the review period)."""
        types = ["TRADE_PROPOSAL", "TRADE_ACCEPT", "TRADE_UPHOLD", "TRADE_VETO"]
        try:
            data = self.league.espn_request.league_get(
                params={"view": "mTransactions2", "scoringPeriodId": scoring_period},
                headers={"x-fantasy-filter": json.dumps({"transactions": {"filterType": {"value": types}}})},
            )
        except Exception as e:
            print(redact(f"[espn] pending trades unavailable: {type(e).__name__}: {e}"), file=sys.stderr)
            return []
        rows = data.get("transactions", []) if isinstance(data, dict) else []
        proposals = {r["id"]: r for r in rows if r.get("type") == "TRADE_PROPOSAL" and r.get("id")}
        by_trade: dict[str, list[dict]] = {}
        for r in rows:
            if r.get("relatedTransactionId"):
                by_trade.setdefault(r["relatedTransactionId"], []).append(r)
        out = []
        for pid, related in by_trade.items():
            accepts = [r for r in related if r.get("type") == "TRADE_ACCEPT"]
            closed = any(r.get("type") in ("TRADE_UPHOLD", "TRADE_VETO") or r.get("status") == "EXECUTED" for r in related)
            if pid not in proposals or not accepts or closed:
                continue
            tx = Transaction(kind="trade", team_ids=[], timestamp=max(r.get("proposedDate") or 0 for r in accepts), pending=True)
            for item in proposals[pid].get("items") or []:
                if item.get("type") != "TRADE" or not item.get("playerId"):
                    continue
                pname = self._player_names.get(item["playerId"]) or f"player {item['playerId']}"
                to_id, from_id = _team_id(item.get("toTeamId")), _team_id(item.get("fromTeamId"))
                if to_id:
                    tx.adds.append((pname, to_id))
                if from_id:
                    tx.drops.append((pname, from_id))
                tx.team_ids += [tid for tid in (to_id, from_id) if tid and tid not in tx.team_ids]
            if tx.adds:
                out.append(tx)
                self.fetch_failed = True
        return out

    @cached_property
    def _player_names(self) -> dict:
        return dict(getattr(self.league, "player_map", {}) or {})

    @cached_property
    def _rostered(self) -> dict:
        """playerId -> roster Player, used to look up positions for draft picks."""
        return {p.playerId: p for t in self.league.teams for p in t.roster}

    @cached_property
    def _nfl_positions(self) -> dict:
        """player name -> position from nflverse, for drafted players who aren't on a roster now (about a quarter of picks)."""
        if not self._is_football:
            return {}
        try:
            from ..analysis.names import player_key
            from ..model.data import week1_rosters

            return {player_key(i["name"]): i["pos"] for i in week1_rosters(self.info().season, self.cache).values()}
        except Exception as e:
            log_unavailable("nfl positions", e)
            return {}

    def draft(self) -> Draft | None:
        from ..analysis.names import player_key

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
                    position=getattr(rp, "position", "") or self._nfl_positions.get(player_key(p.playerName or ""), ""),
                    pro_team=getattr(rp, "proTeam", ""),
                    price=p.bid_amount or None,
                    keeper=bool(p.keeper_status),
                )
            )
        return out

    def rosters(self) -> dict[str, list[RosterPlayer]]:
        return {
            str(t.team_id): [RosterPlayer(platform_id=str(p.playerId), name=p.name, position=getattr(p, "position", "")) for p in t.roster]
            for t in self.league.teams
        }

    def future_picks(self) -> dict[str, list[FuturePick]]:
        return {}  # ESPN doesn't expose tradeable future picks

    def champion(self) -> str | None:
        final = self.info().final_week
        for m in self._raw_schedule:
            if m["matchupPeriodId"] == final and m.get("playoffTierType") == "WINNERS_BRACKET" and m.get("winner") in ("HOME", "AWAY"):
                return str((m.get(m["winner"].lower()) or {}).get("teamId"))
        return None

    def faab_left(self) -> dict[str, int]:
        budget = self.info().faab_budget
        return {str(t.team_id): budget - int(getattr(t, "acquisition_budget_spent", 0) or 0) for t in self.league.teams} if budget else {}

    def upcoming_draft(self) -> DraftBoard | None:
        return None  # ESPN's API doesn't expose the draft order before the draft; pass your slot instead
