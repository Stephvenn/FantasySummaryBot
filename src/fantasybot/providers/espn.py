"""ESPN adapter, built on the community `espn-api` package (ESPN has no official API).

Public leagues need only the league id. Private leagues also need the `espn_s2`
and `SWID` cookies from a logged-in browser session.
"""

from __future__ import annotations

import importlib
import json
import sys
from dataclasses import replace
from functools import cached_property
from pathlib import Path
from types import SimpleNamespace

from ..models import Draft, DraftBoard, DraftPick, FuturePick, LeagueInfo, RosterPlayer, Matchup, PlayerLine, Side, Team, Transaction
from ..net import client, redact
from ..weeks import nfl_games_over
from .base import CachingMixin

ESPN_SPORT_MODULES = {
    "nfl": "football",
    "nba": "basketball",
    "wnba": "wbasketball",
    "mlb": "baseball",
    "nhl": "hockey",
}
BENCH_SLOTS = {"BE", "IR", "Bench"}
HEALTHY = {None, "", "ACTIVE", "NORMAL"}


def _route_espn_through_budget() -> None:
    """espn-api calls `requests.get` directly; send those through our throttled, budgeted client."""
    import espn_api.requests.espn_requests as espn_requests

    espn_requests.requests = SimpleNamespace(get=lambda *a, **kw: client("espn").get(*a, **kw))


def _team_id(raw) -> str | None:
    """ESPN uses None, 0 or -1 for 'no team' (free agents, waivers)."""
    try:
        return str(raw) if int(raw) > 0 else None
    except (TypeError, ValueError):
        return None


ESPN_BENCH_SLOTS = {"BE", "IR"}
# ESPN slot labels -> the Sleeper-style names the analysis uses.
ESPN_SLOT_NAMES = {"RB/WR/TE": "FLEX", "OP": "SUPER_FLEX", "RB/WR": "WRRB_FLEX", "WR/TE": "REC_FLEX", "D/ST": "DEF"}


def _real_projection(value):
    """ESPN reports -1 when a player has no projection."""
    return value if value is not None and value >= 0 else None


class EspnProvider(CachingMixin):
    platform = "espn"

    def __init__(
        self,
        league_id: str,
        sport: str,
        season: int,
        espn_s2: str | None = None,
        swid: str | None = None,
        league=None,  # inject a pre-built league object (used in tests)
        cache_dir: str | Path = ".cache",
    ):
        self.sport = sport
        self.league_id = str(league_id)
        self._init_cache(cache_dir)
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
            final_week=max((m["matchupPeriodId"] for m in self._raw_schedule), default=0) if self._is_football else 0,
            faab_budget=int(getattr(st, "acquisition_budget", 0) or 0) if getattr(st, "faab", False) else 0,
            **self._lineup_format(st),
        )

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
            "starter_slots": sum(n for pos, n in slots.items() if pos not in ESPN_BENCH_SLOTS),
            "lineup": tuple(ESPN_SLOT_NAMES.get(pos, pos) for pos, n in slots.items() if pos not in ESPN_BENCH_SLOTS for _ in range(n)),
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
                    # a football week is final once the calendar says its games are over; a basketball week once ESPN has named a winner
                    final=self._games_over(m["matchupPeriodId"]) if self._is_football else (m.get("winner") or "UNDECIDED") != "UNDECIDED",
                )
            )
        return out

    def _scores_only(self, week: int) -> list[Matchup]:
        return [m for m in self.schedule() if m.week == week]

    def _games_over(self, week: int) -> bool:
        return nfl_games_over(self.league.year, week)

    def matchups(self, week: int) -> list[Matchup]:
        if self._categories:
            return self._scores_only(week)
        games = self.cached_matchups(week, lambda: self._fetch_matchups(week))
        if self._is_football:  # judged now, not when the week was cached
            over = self._games_over(week)
            games = [replace(m, final=over) for m in games]
        return games

    def _fetch_matchups(self, week: int) -> list[Matchup]:
        try:
            boxes = self.league.box_scores(week) if self._is_football else self.league.box_scores(matchup_period=week)
        except Exception:
            # Box scores fail for old seasons / some private settings; fall back to scores only.
            return self._scores_only(week)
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
            projected=float(projected) if projected is not None and float(projected) >= 0 else None,  # ESPN uses -1 for "no projection"
            lineup=[
                PlayerLine(
                    name=p.name,
                    position=getattr(p, "position", ""),
                    pro_team=getattr(p, "proTeam", ""),
                    points=float(getattr(p, "points", 0) or 0),
                    projected=_real_projection(getattr(p, "projected_points", None)),
                    injury_status=None
                    if getattr(p, "injuryStatus", None) in HEALTHY
                    else p.injuryStatus,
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
        """The period's transactions. ESPN sometimes returns a record with no `status`, which crashes the library's
        parser (and would lose the whole period's moves); when that happens, retry without the incomplete records."""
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
                del request.league_get  # back to the library's own method

    def _fetch_period(self, week: int) -> list[Transaction]:
        raw = []
        for sp in self._scoring_periods(week):
            try:
                raw += self._transactions(sp)
            except Exception as e:  # one bad period (e.g. "No transactions found") mustn't hide the others
                if "No transactions found" not in str(e):
                    self.fetch_failed = True  # a real failure, not just an empty period: don't cache this week's answer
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
        """Trades the other side has accepted that the league hasn't yet upheld or vetoed (the review period).

        ESPN shows these as a status-less TRADE_ACCEPT with no items, beside the original TRADE_PROPOSAL (which holds the
        players). A finished trade also has an EXECUTED accept and a TRADE_UPHOLD; a plain open offer has no accept at all;
        old accepts whose proposal is gone are stale. So: an accept + its still-listed proposal and nothing that closes it."""
        types = ["TRADE_PROPOSAL", "TRADE_ACCEPT", "TRADE_UPHOLD", "TRADE_VETO"]
        try:
            data = self.league.espn_request.league_get(
                params={"view": "mTransactions2", "scoringPeriodId": scoring_period},
                headers={"x-fantasy-filter": json.dumps({"transactions": {"filterType": {"value": types}}})},
            )
        except Exception as e:  # losing the pending trades must never break the report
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
                    continue  # draft picks and other items can't be placed on a lineup
                pname = self._player_names.get(item["playerId"]) or f"player {item['playerId']}"
                to_id, from_id = _team_id(item.get("toTeamId")), _team_id(item.get("fromTeamId"))
                if to_id:
                    tx.adds.append((pname, to_id))
                if from_id:
                    tx.drops.append((pname, from_id))
                tx.team_ids += [tid for tid in (to_id, from_id) if tid and tid not in tx.team_ids]
            if tx.adds:
                out.append(tx)
                self.fetch_failed = True  # don't cache this week: the trade will be upheld or vetoed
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
        except Exception:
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
