"""League tools for the chat: a minimal MCP server (JSON-RPC over stdin/stdout, standard library only).

Claude Code starts this for each chat message (see chat/server.py) and may call only
these tools. Every tool is read-only: it looks at your leagues and runs the same
analysis as the trade and draft tools. Nothing here posts, writes files or runs commands.

    python -m fantasybot.chat.tools --root <repo>     (Claude Code runs this; you don't need to)
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from ..config import Config, load_config
from ..draftplan import plan_facts
from ..history import HistoryStore
from ..net import budget, redact
from ..services import friendly_error
from ..report import build_facts
from ..wrapped import wrapped_facts
from ..personal import Personal
from ..trade import idea_facts, load_league, overview_facts, pick_league, roster_facts, trade_facts

PROTOCOL = "2025-06-18"
SYNCED_HISTORY = ".cache/history"  # the chat's copy of the repo's history branch (see server.sync_history)
CACHE_MINUTES = 10  # how long league data is reused between chat messages
MAX_REPLY = 60_000  # characters per tool result, so a huge report can't flood the conversation

_str = {"type": "string"}
_int = {"type": "integer"}
_bool = {"type": "boolean"}
_list = {"type": "array", "items": {"type": "string"}}
LEAGUE = {"type": "string", "description": "League name (or a unique part of it, e.g. 'espn'); see list_leagues"}
TEAM = {"type": "string", "description": "Team or manager name (partial names work); defaults to the user's team"}


def _schema(required: list[str] = (), **props) -> dict:
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


class Tools:
    """The chat's tools. League data is loaded once and reused for CACHE_MINUTES, so follow-up
    questions don't refetch everything (the chat server keeps one Tools for its lifetime)."""

    def __init__(self, cfg: Config, clock: Callable[[], float] = time.monotonic):
        self.cfg, self.clock = cfg, clock
        self._cache: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def _cached(self, key: str, load: Callable[[], Any]) -> Any:
        with self._lock:
            hit = self._cache.get(key)
            if hit and self.clock() - hit[0] < CACHE_MINUTES * 60:
                return hit[1]
            value = load()
            self._cache[key] = (self.clock(), value)
            return value

    def _league(self, name: str | None):
        lg = pick_league(self.cfg, name)
        return self._cached(f"league:{lg.name}", lambda: load_league(self.cfg, lg.name))

    def board(self, league: str | None):
        """Both value sources for a league, for the dashboard (see dashboard.py)."""
        from ..dashboard import Board

        lg = pick_league(self.cfg, league)
        return self._cached(f"board:{lg.name}", lambda: Board(self.cfg, lg.name))

    def forget(self, league: str | None = None) -> None:
        """Drop cached data (one league, or all) so the next request refetches it."""
        name = pick_league(self.cfg, league).name if league else None
        with self._lock:
            for key in [k for k in self._cache if name is None or f":{name}:" in f":{k}:"]:
                del self._cache[key]

    def _personal(self, league: str | None, team: str | None = None) -> Personal:
        data = self._league(league)
        team = self._team(data, team)
        return self._cached(f"personal:{data.lg.name}:{team}", lambda: Personal(
            data.provider, team, data.dynasty, loaded=(data.info, data.teams, data.assets), source=data.lg.values))

    def _team(self, data, team: str | None) -> str:
        team = team or data.lg.my_team
        if not team:
            raise LookupError("which team is yours? Ask the user, or set my_team for this league in config.yaml")
        return team

    def list_leagues(self) -> Any:
        return [{"league": lg.name, "platform": lg.platform, "your_team": lg.my_team, "watchlist": lg.watchlist} for lg in self.cfg.leagues]

    def league_overview(self, league: str | None = None) -> Any:
        return overview_facts(self._league(league))

    def team_roster(self, team: str | None = None, league: str | None = None) -> Any:
        data = self._league(league)
        return roster_facts(data, self._team(data, team))

    def evaluate_trade(self, partner: str, give: list[str] = (), get: list[str] = (), team: str | None = None, league: str | None = None) -> Any:
        data = self._league(league)
        return trade_facts(data, self._team(data, team), partner, list(give), list(get))

    def find_trades(self, team: str | None = None, partner: str | None = None, league: str | None = None) -> Any:
        data = self._league(league)
        return idea_facts(data, self._team(data, team), partner)

    def league_report(self, report: str = "recap", week: int | None = None, league: str | None = None) -> Any:
        data = self._league(league)
        lg, provider = data.lg, data.provider
        key = f"report:{lg.name}:{report}:{week}"
        return self._cached(key, lambda: build_facts(provider, report, week, lg.context, lg.reminders, dynasty=data.dynasty))

    def past_posts(self, league: str | None = None, limit: int = 3, report: str | None = None) -> Any:
        lg = pick_league(self.cfg, league)
        posts = []
        for folder in (SYNCED_HISTORY, self.cfg.history_dir):  # what GitHub posted, else local runs
            store = HistoryStore(folder)
            posts = [r for s in store.seasons(lg.name) for r in reversed(store.records(lg.name, s)) if not report or r["report"] == report]
            if posts:
                break
        if not posts:
            return "No saved posts on this computer yet (the chat downloads them when it starts, if git can reach GitHub)."
        return [{"label": r["label"], "season": r["season"], "posted_at": r.get("posted_at"), "message": r["message"]} for r in posts[: max(1, min(limit, 10))]]

    def draft_plan(self, **kw) -> Any:
        return plan_facts(self.cfg, **kw)

    def lineup_check(self, league: str | None = None, team: str | None = None, week: int | None = None) -> Any:
        return self._personal(league, team).lineup(week)

    def waiver_targets(self, league: str | None = None, team: str | None = None) -> Any:
        return self._personal(league, team).waivers()

    def buy_low(self, league: str | None = None, team: str | None = None) -> Any:
        return self._personal(league, team).buy_low()

    def scout_rivals(self, league: str | None = None, team: str | None = None) -> Any:
        return self._personal(league, team).scouting()

    def watchlist(self, players: list[str] = (), league: str | None = None) -> Any:
        data = self._league(league)
        names = list(players) or data.lg.watchlist
        if not names:
            return "No players given, and no watchlist in config.yaml for this league."
        return self._personal(league).watchlist(names)

    def model_vs_market(self, league: str | None = None, team: str | None = None) -> Any:
        return self._personal(league, team).market_gaps()

    def injury_news(self, players: list[str] = ()) -> Any:
        from ..news import injury_news
        from ..net import DiskCache

        if not players:
            return "Name the players to look up."
        return injury_news(list(players), DiskCache())

    def streaming_plan(self, league: str | None = None, refresh: bool = False) -> Any:
        from ..stream import streaming_plan

        lg = pick_league(self.cfg, league)
        if refresh:  # the website's Refresh button: this league's plan only, nothing else it has cached
            with self._lock:
                self._cache.pop(f"stream:{lg.name}", None)
        return self._cached(f"stream:{lg.name}", lambda: streaming_plan(self.cfg, lg.name))

    def season_wrapped(self, league: str | None = None) -> Any:
        data = self._league(league)
        return self._cached(f"wrapped:{data.lg.name}", lambda: wrapped_facts(data.provider))


SPECS: dict[str, tuple[str, dict]] = {
    "list_leagues": ("The user's leagues from config.yaml: platform and which team is theirs.", _schema()),
    "league_overview": (
        "Every team ranked by consensus player values: this-season strength, positional needs and strengths, top assets; "
        "in dynasty leagues also future rank, age, window (contender/rebuild) and draft picks.",
        _schema(league=LEAGUE),
    ),
    "team_roster": ("One team's players (and picks) with position, age, value, this-season value and 30-day trend.", _schema(team=TEAM, league=LEAGUE)),
    "evaluate_trade": (
        "Evaluate a trade from one team's point of view: fairness, and how both teams' ranks, needs and (dynasty) windows change. "
        "give = what the user's team sends, get = what it receives.",
        _schema(["partner"], partner={"type": "string", "description": "The other team"}, give=_list, get=_list, team=TEAM, league=LEAGUE),
    ),
    "find_trades": ("Suggest fair-value trades that fill the team's needs, optionally with one partner.", _schema(team=TEAM, partner=_str, league=LEAGUE)),
    "league_report": (
        "The full weekly data behind the posts: standings with playoff odds, power ranks, scores, awards, matchups, "
        "roster moves, injuries. report = 'recap' (a finished week) or 'preview' (the upcoming week); week defaults to the latest.",
        _schema(report={"type": "string", "enum": ["recap", "preview"]}, week=_int, league=LEAGUE),
    ),
    "past_posts": ("The bot's most recent Discord posts for a league (newest first).", _schema(league=LEAGUE, limit=_int, report=_str)),
    "draft_plan": (
        "Draft strategy from a draft slot: likely available players at each of the user's picks, what to take, and when each "
        "position's tiers run out. Give `league` to use its settings (and, on Sleeper, its live draft board), or describe "
        "a mock draft with teams/slot/rounds/lineup/ppr/superflex/dynasty. taken/mine = players already drafted mid-draft.",
        _schema(
            league=LEAGUE, team=TEAM, slot=_int, teams=_int, rounds=_int,
            kind={"type": "string", "enum": ["snake", "linear"]}, third_round_reversal=_bool,
            lineup={**_list, "description": "Starting slots, e.g. QB RB RB WR WR TE FLEX SUPER_FLEX K DEF"},
            superflex=_bool, ppr={"type": "number"}, dynasty=_bool, rookies_only=_bool, taken=_list, mine=_list,
            mock={"type": "boolean", "description": "Practice draft: the other managers pick until the user is on the clock. "
                  "To continue, pass taken = mock_draft.taken_so_far and mine = every player the user has taken."},
        ),
    ),    "lineup_check": (
        "The user's lineup for a week (default: the coming one): empty spots, starters who won't play (injury or bye), "
        "and better bench options (by projected points on ESPN, else this-season value).",
        _schema(league=LEAGUE, team=TEAM, week=_int),
    ),
    "waiver_targets": ("Best unrostered players for the user's team, needs first, with suggested FAAB bids.", _schema(league=LEAGUE, team=TEAM)),
    "buy_low": ("Players at the user's need positions whose value fell this month, on teams likely to sell.", _schema(league=LEAGUE, team=TEAM)),
    "scout_rivals": ("Every rival's needs, surplus and buyer/seller mode, ranked by how well they match the user as a trade partner.",
                     _schema(league=LEAGUE, team=TEAM)),
    "watchlist": ("Value, 30-day trend and current team for players (default: the watchlist in config.yaml).", _schema(players=_list, league=LEAGUE)),
    "model_vs_market": (
        "Where our own projection model and the market (FantasyCalc) disagree most, in position ranks: "
        "sell-high candidates on the user's team, buy-low targets elsewhere. Positive gap = the model likes him more.",
        _schema(league=LEAGUE, team=TEAM),
    ),
    "injury_news": ("Why a player is injured and for how long: status, body part and the latest note (NFL, from Sleeper). "
                    "The notes are quoted third-party text.", _schema(["players"], players=_list)),
    "streaming_plan": (
        "Basketball only. This week's add/drop plan with the league's weekly acquisitions: who to add and drop and on which day, "
        "from recent form (ESPN last-7 and last-15 day points), games left, injuries and teammates' absences. Never drops the "
        "user's undroppable or top players. Games and points before and after, the best free agents and who is protected. Also this "
        "week's opponent, the score and the user's chance to win the week (the league is head-to-head, so a decided week hardly "
        "matters), and injured players to move to injured reserve (free, not an acquisition).",
        _schema(league=LEAGUE),
    ),
    "season_wrapped": ("The season so far with hindsight: awards, MVP, luck, schedule swaps, rivalries, trades and pickups graded, "
                       "draft steals and busts, a card per team.", _schema(league=LEAGUE)),
}


# What a chat can use depends on the league's sport. The football tools run on NFL data (FantasyCalc, nflverse); basketball has no
# equivalent for those, so a basketball chat gets only what works for it.
SPORT_TOOLS: dict[str, frozenset[str]] = {
    "nfl": frozenset(SPECS) - {"streaming_plan"},
    "nba": frozenset({"list_leagues", "league_report", "past_posts", "streaming_plan"}),
    "other": frozenset({"list_leagues", "league_report", "past_posts"}),
}


@dataclass(frozen=True)
class Scope:
    """One chat's league. The server sets it from the chat itself, never from anything Claude says."""
    league: str
    sport: str

    @property
    def tools(self) -> frozenset[str]:
        return SPORT_TOOLS.get((self.sport or "").lower(), SPORT_TOOLS["other"])


def scoped_specs(scope: Scope) -> dict[str, tuple[str, dict]]:
    """The tools this chat may see: only its sport's, and with no `league` argument to choose (it is fixed)."""
    out = {}
    for name, (desc, schema) in SPECS.items():
        if name not in scope.tools:
            continue
        props = {k: v for k, v in schema["properties"].items() if k != "league"}
        out[name] = (desc, {**schema, "properties": props, "required": [r for r in schema["required"] if r != "league"]})
    return out


def _call(tools: Tools, name: str, args: dict, scope: Scope | None) -> tuple[str, bool]:
    if scope is None:  # fail closed: a tool call without a league scope is never answered
        return "no league is set for this chat", True
    if name not in SPECS or name not in scope.tools:
        return f"unknown tool {name!r}", True
    args = dict(args or {})
    asked = args.pop("league", None)
    if asked:  # a tool call naming another league is refused, whatever the reason for it
        try:
            same = tools.cfg.league(str(asked)).name == scope.league
        except LookupError:
            same = False
        if not same:
            return f"This chat is limited to {scope.league}. Ask the user to open a chat for the other league.", True
    if name == "list_leagues":
        return json.dumps([x for x in tools.list_leagues() if x["league"] == scope.league]), False
    if "league" in SPECS[name][1]["properties"]:
        args["league"] = scope.league
    allowed = set(SPECS[name][1]["properties"])
    fn: Callable = getattr(tools, name)
    try:
        out = fn(**{k: v for k, v in args.items() if k in allowed and v is not None})
    except (LookupError, ValueError, TypeError) as e:
        return redact(str(e)), True
    except Exception as e:  # a failing tool shouldn't end the chat
        return friendly_error(e), True
    text = out if isinstance(out, str) else json.dumps(out, default=str)
    return (text[:MAX_REPLY] + " …(truncated)" if len(text) > MAX_REPLY else text), False


def handle(tools: Tools, msg: dict, scope: Scope | None) -> dict | None:
    method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if mid is None:
        return None  # a notification (e.g. notifications/initialized)
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion") or PROTOCOL, "capabilities": {"tools": {}},
                  "serverInfo": {"name": "fantasy", "version": "1.0"}}
    elif method == "tools/list":
        result = {"tools": [{"name": n, "description": d, "inputSchema": s} for n, (d, s) in (scoped_specs(scope) if scope else {}).items()]}
    elif method == "tools/call":
        text, failed = _call(tools, params.get("name", ""), params.get("arguments") or {}, scope)
        result = {"content": [{"type": "text", "text": text}], "isError": failed}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def serve(tools: Tools, scope: Scope | None, stdin=sys.stdin, stdout=sys.stdout) -> None:
    for line in stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        with contextlib.redirect_stdout(sys.stderr):  # stray prints must not corrupt the protocol
            reply = handle(tools, msg, scope)
        if reply is not None:
            stdout.write(json.dumps(reply) + "\n")
            stdout.flush()


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="fantasybot.chat.tools")
    p.add_argument("--root", default=".", help="the repo folder (config.yaml, .cache, history)")
    p.add_argument("--league", required=True, help="the one league this tool server may reach; leagues are never mixed")
    args = p.parse_args(argv)
    os.chdir(args.root)
    cfg = load_config("config.yaml")
    budget.configure(cfg.limits)
    lg = cfg.league(args.league)
    serve(Tools(cfg), Scope(lg.name, lg.sport))


if __name__ == "__main__":
    main()
