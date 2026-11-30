"""The weekly streaming plan for an ESPN basketball league: who to add and drop with this week's acquisitions.

Reads ESPN's own last-7 and last-15 day points and minutes (already scored with the league's rules), its projection, the NBA
schedule, injuries and your roster, then picks the moves that earn the most points that count this week and next, plus each
player's keeper value for the rest of the season: what he scores above the level the free-agent pool always offers (see
analysis/streaming.py). It only recommends: you make the moves in the ESPN app. No AI is used.

    .venv/bin/fantasy-stream --league "ESPN Basketball"          (add --json for the raw data)
"""

from __future__ import annotations

import argparse
import json

from .analysis.names import match, player_key
from .analysis.streaming import (BIG_MINUTES, DECIDED, MAX_MINUTES, OUT, OUT_NEXT_WEEK, RETURN_CONFIDENCE, SHORT_GAME, Player, Stint, back_from_injury, expected_minutes,
                                 acquisition_cost, future_week_weights, game_spread, keeper_value, minutes_gained, plan_moves, play_prob, points_per_minute,
                                 replacement_level, side_spread, stream_games, this_week_weight, tier, roles, week_spread, week_total, win_chance)
from .config import Config, LeagueConfig, load_config
from .net import DiskCache, client
from .nba import _fetch_players
from .services import make_provider
from .trade import pick_league

DEFAULT_MOVES = 4
INJURY_FEED = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"  # ESPN's public feed: the fantasy API gives no return dates
IR_STATUSES = {"OUT", "INJURY_RESERVE"}  # a player with one of these can be moved to an injured-reserve spot
RESERVE_GAIN = 25.0  # until Thursday, a move must gain this many points to use up the last acquisitions held in reserve
NOT_SLOTS = ("BE", "IR", "")

_connections: dict[str, object] = {}  # one ESPN connection per league (setting it up takes ~3s); only its NBA schedule is read from it


def _connect(lg: LeagueConfig):
    if lg.name not in _connections:
        _connections[lg.name] = make_provider(lg).league
    return _connections[lg.name]


def _parse_injuries(feed: dict) -> dict[str, dict]:
    """ESPN's injuries feed as {player_key: {return, kind, status}}, for the players it gives an expected return date for."""
    out = {}
    for team in feed.get("injuries", []):
        for item in team.get("injuries", []):
            details = item.get("details") or {}
            if details.get("returnDate") and (item.get("athlete") or {}).get("displayName"):
                out[player_key(item["athlete"]["displayName"])] = {"return": details["returnDate"], "kind": (details.get("type") or "").lower(),
                                                                   "status": item.get("status")}
    return out


def _injury_feed() -> dict[str, dict] | None:
    """Every injured NBA player's expected return date, cached for half an hour; None if ESPN's feed can't be reached (the plan then
    falls back on the injury status alone)."""
    try:
        feed = DiskCache().get_or_fetch("espn-nba-injuries", lambda: client("espn").get(INJURY_FEED).json(), max_age=1800, service="espn")
        return _parse_injuries(feed)
    except Exception:  # noqa: BLE001  the feed is a bonus: never let it stop the plan
        return None


def _parse(raw: dict, season: int) -> dict:
    """One ESPN player entry: scoring rate and usual minutes (from his splits and last games), team, slots, status and who owns him."""
    from espn_api.basketball.constant import POSITION_MAP

    pl = raw["player"]
    stats = {s["id"]: s for s in pl.get("stats", [])}

    def split(prefix: str) -> tuple[float, float, int]:
        """(fantasy points, minutes, games) of one split: 01 = last 7 days, 02 = last 15, 00 = season, 10 = ESPN's projection."""
        s = stats.get(f"{prefix}{season}")
        if not s or not s.get("appliedAverage"):
            return 0.0, 0.0, 0
        return s["appliedTotal"], (s.get("stats") or {}).get("40") or 0.0, round(s["appliedTotal"] / s["appliedAverage"])

    (p7, m7, g7), (p15, m15, _), (ps, ms, gs), (pp, mp, gp) = split("01"), split("02"), split("00"), split("10")
    entries = sorted(((s.get("scoringPeriodId", 0), (s.get("stats") or {}).get("40"), s.get("appliedTotal")) for s in pl.get("stats", [])
                      if s.get("statSplitTypeId") == 5 and s.get("seasonId") == season and (s.get("stats") or {}).get("40")), reverse=True)
    logs = [(period, minutes) for period, minutes, _ in entries]
    names = [POSITION_MAP.get(i) for i in pl.get("eligibleSlots", [])]
    status = pl.get("injuryStatus")
    season_mpg = ms / gs if gs else 0.0
    return {
        "id": pl["id"], "name": pl["fullName"], "team": pl.get("proTeamId", 0), "owner": raw.get("onTeamId", 0),
        "entry": raw.get("status"), "droppable": pl.get("droppable", True),
        "slots": frozenset(n for n in names if isinstance(n, str) and n not in NOT_SLOTS),
        "status": None if status in (None, "", "ACTIVE", "NORMAL") else status,
        "rate": points_per_minute([(p7, m7), (p15, m15), (ps, ms)], (pp, mp) if mp else None),
        "logs": logs, "points_logs": [pts for _, _, pts in entries[:5] if pts is not None], "mpg7": m7 / g7 if g7 else None, "g7": g7, "season_mpg": season_mpg, "proj_mpg": mp / gp if gp else None,
    }


def _settle(rows: list[dict], games: dict[int, set[int]], today: int | None = None) -> set[int]:
    """Work out each player's usual minutes. ESPN's game log is his team's last five games, so one of those with no entry for him was
    missed. (The window ends at the latest game anyone on his team has a log for, which covers a game that finished today.)
    Returns the teams whose game today is already over: it's in the score, so it isn't a game left to play."""
    latest: dict[int, int] = {}
    for r in rows:
        for period, _ in r["logs"]:
            latest[r["team"]] = max(latest.get(r["team"], 0), period)
    for r in rows:
        window = sorted(d for d in games.get(r["team"], ()) if d <= latest.get(r["team"], 0))[-5:]
        logged = {period for period, _ in r["logs"]}
        minutes = [m for _, m in r["logs"]][:5]
        missed = sum(1 for d in window if d not in logged) if len(window) == 5 else 0
        season = r["season_mpg"] or None
        r["mins"] = expected_minutes(minutes, r["mpg7"], r["g7"], season, r["proj_mpg"], missed)
        r["injury_note"] = None
        short = bool(season) and any(m < SHORT_GAME * season for m in minutes)
        if back_from_injury(minutes, season, missed) and (missed >= 2 or short):  # one missed game could be a night off
            seen = ("missed %d of his last 5 games" % missed) if missed >= 2 else ("played only %.0f min in a recent game" % min(minutes))
            r["injury_note"] = "coming back from injury? %s (%.0f min a game, season avg %.0f)" % (seen, r["mins"], r["season_mpg"])
    return {team for team, period in latest.items() if period == today}


def _apply_returns(rows: list[dict], injuries: dict[str, dict], schedule: dict, first: int) -> None:
    """Give each injured player his expected first day back (a scoring period) and a note to show. A player ESPN lists as healthy is left
    alone, whatever the feed says. Players the feed doesn't cover keep None and fall back on the injury status."""
    for r in rows:
        r["back"], r["return_note"] = None, None
        info = injuries.get(player_key(r["name"]))
        if not info or not r["status"]:
            continue
        back = _period_of(schedule, first, info["return"])
        if back is None:
            continue
        from datetime import date

        when = date.fromisoformat(info["return"])
        r["back"] = back
        r["return_note"] = "%s %s %d%s" % ("out until" if back - first >= 7 else "expected back", when.strftime("%a %b"), when.day, f" ({info['kind']})" if info["kind"] else "")


def _players(rows: list[dict], first: int | None = None, next_mid: int | None = None) -> dict[int, Player]:
    """Everyone's expected points per game: rate x minutes (more when teammates are out) x the odds he plays; and the same for next week,
    when the minutes of a teammate still out then (back after `next_mid`, the middle of next week, or out with no date: at the odds he's
    still out) carry over."""
    out_by_team: dict[int, list[tuple[int, str, float, frozenset]]] = {}
    still_out: dict[int, float] = {}  # absent player's id -> the odds he's still out next week
    mates_by_team: dict[int, list[tuple[int, float, frozenset]]] = {}
    for r in rows:
        if r["status"] in OUT:
            back = r.get("back")
            if r["mins"] >= BIG_MINUTES and (back is None or first is None or back - first >= 3):  # one back in a day or two isn't a hole to fill
                out_by_team.setdefault(r["team"], []).append((r["id"], r["name"], r["mins"], r["slots"]))
                if next_mid is not None:
                    still_out[r["id"]] = (1 - OUT_NEXT_WEEK) if back is None else float(back > next_mid)
        else:
            mates_by_team.setdefault(r["team"], []).append((r["id"], r["mins"], r["slots"]))
    players = {}
    for r in rows:
        absent = out_by_team.get(r["team"], [])
        gains = [] if r["status"] in OUT else minutes_gained(r["id"], absent, mates_by_team.get(r["team"], []))
        extra = sum(g for _, g in gains)
        odds = {name: still_out.get(oid, 0.0) for oid, name, _, _ in absent}
        extra_next = sum(g * odds.get(name, 0.0) for name, g in gains)
        reasons = []
        if r["mins"] - r["season_mpg"] >= 3 and r["season_mpg"]:
            reasons.append("minutes up: %.0f lately vs %.0f this season" % (r["mins"], r["season_mpg"]))
            extra /= 2  # his recent games already show part of the change
            extra_next /= 2
        mins = max(r["mins"], min(MAX_MINUTES, r["mins"] + extra))
        mins_next = max(r["mins"], min(MAX_MINUTES, r["mins"] + extra_next))
        if mins - r["mins"] >= 1:
            reasons.append("teammate out: %s (+%.0f min)" % (", ".join(n for n, _ in gains), mins - r["mins"]))
        if r["injury_note"] and r["status"] not in OUT:
            reasons.append(r["injury_note"])
        back = r.get("back")  # ESPN's expected first day back, when it gives one
        if r.get("return_note"):
            reasons.append(r["return_note"])
        elif r["status"]:
            reasons.append(r["status"].replace("_", " ").lower())
        usual = r["rate"] * r["mins"]
        # With a return date he misses exactly the games before it (the planner skips them) and plays after it with RETURN_CONFIDENCE; without
        # one, his status alone sets the odds he plays any given game.
        prob = RETURN_CONFIDENCE if back is not None else play_prob(r["status"])
        next_odds = RETURN_CONFIDENCE if back is not None else (OUT_NEXT_WEEK if r["status"] in OUT else 1.0)
        players[r["id"]] = Player(r["id"], r["name"], r["team"], r["slots"], r["rate"] * mins * prob, usual, tuple(reasons), r["rate"] * mins_next * next_odds,
                                  game_spread(r["points_logs"], usual), back_day=back or 0)
    return players


def _slot_counts(settings: dict) -> dict[str, int]:
    from espn_api.basketball.constant import POSITION_MAP

    counts = settings["settings"]["rosterSettings"]["lineupSlotCounts"]
    return {POSITION_MAP[int(k)]: n for k, n in counts.items() if n and POSITION_MAP.get(int(k)) not in NOT_SLOTS}


def _ir_slots(settings: dict) -> int:
    """How many injured-reserve spots the league has (they don't count toward the roster limit)."""
    return int(settings["settings"]["rosterSettings"]["lineupSlotCounts"].get("13", 0))


def _opponent(data: dict, me: dict, period: int) -> tuple[dict, float, float] | None:
    """This week's opponent's team and both current scores, or None in a week with no matchup."""
    for m in data.get("schedule", []):
        home, away = m.get("home") or {}, m.get("away") or {}
        if m.get("matchupPeriodId") == period and me["id"] in (home.get("teamId"), away.get("teamId")):
            mine, theirs = (home, away) if home.get("teamId") == me["id"] else (away, home)
            opp = next((t for t in data["teams"] if t["id"] == theirs.get("teamId")), None)
            if opp:
                return opp, float(mine.get("totalPoints") or 0.0), float(theirs.get("totalPoints") or 0.0)
    return None


def _tag_moves(moves: list[dict], first: int, real_open: int, to_ir: list[str]) -> None:
    """Say when each move is made and, for an add that drops nobody, where the roster spot comes from: one that's really open, or one
    freed by first moving an injured player to injured reserve (which the add depends on)."""
    for m in moves:
        m["when"] = "today" if m["day"] == first else "later"
        if m["drop"] is None:
            if real_open > 0:
                real_open -= 1
            else:
                m["via_ir"] = list(to_ir)


def _bench_size(settings: dict) -> int:
    """How many players fit on the roster, not counting injured-reserve spots."""
    from espn_api.basketball.constant import POSITION_MAP

    counts = settings["settings"]["rosterSettings"]["lineupSlotCounts"]
    return sum(n for k, n in counts.items() if POSITION_MAP.get(int(k)) != "IR")


def _anchor(schedule: dict, first: int):
    """(a scoring period near `first` that has a game, that game's date): the scoring period's calendar date, to count days from. Days are
    Eastern time, which is how ESPN cuts them. None if the schedule has no dates."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    dated = {}
    for sched in schedule.values():
        for d, games in sched.items():
            if games and games[0].get("date"):
                dated.setdefault(int(d), games[0]["date"])
    if not dated:
        return None
    near = min(dated, key=lambda d: (abs(d - first), d))  # an off-day has no game to date it, so use the closest day that does
    return near, datetime.fromtimestamp(dated[near] / 1000, ZoneInfo("America/New_York")).date()


def _first_weekday(schedule: dict, first: int) -> int | None:
    """Weekday (Monday = 0) of scoring period `first`, found by dating it from the NBA schedule. None if the schedule has no dates."""
    from datetime import timedelta

    anchor = _anchor(schedule, first)
    return None if anchor is None else (anchor[1] + timedelta(days=first - anchor[0])).weekday()


def _period_of(schedule: dict, first: int, day: str) -> int | None:
    """The scoring period on a calendar date ("2026-11-18"), or None if it can't be worked out."""
    from datetime import date

    anchor = _anchor(schedule, first)
    try:
        return None if anchor is None else anchor[0] + (date.fromisoformat(day) - anchor[1]).days
    except ValueError:
        return None


def _days_to_sunday(schedule: dict, first: int) -> list[int] | None:
    """Scoring periods from `first` through that week's Sunday: the fantasy week runs Monday to Sunday."""
    weekday = _first_weekday(schedule, first)
    return None if weekday is None else list(range(first, first + 7 - weekday))


def _week_number(schedule: dict, first: int) -> int | None:
    """The fantasy week (Monday to Sunday) scoring period `first` falls in: week 1 runs from day 1, the season's first day, to the
    first Sunday. None if the schedule has no dates."""
    weekday = _first_weekday(schedule, first)
    if weekday is None:
        return None
    day_one = (weekday - (first - 1)) % 7
    return 1 + (first - 1 + day_one) // 7


def _matchup_weeks(data: dict, period: int, week: int | None) -> tuple[int, int]:
    """(this week's number, the last week of this matchup). ESPN lists each matchup's fantasy weeks (a basketball scoring period is a
    day, so these are week numbers, not scoring periods): one each in the regular season, often two in a playoff round ("19": [19, 20])."""
    listed = sorted((data["settings"]["scheduleSettings"].get("matchupPeriods") or {}).get(str(period)) or [])
    if len(listed) == 1:
        return listed[0], listed[0]
    if not listed:
        return week or period, week or period
    now = week if week is not None and listed[0] <= week <= listed[-1] else listed[0]
    return now, listed[-1]


def _week_days(data: dict, period: int) -> tuple[list[int], str | None]:
    """The scoring periods (days) of a matchup, and a note, since without dates its end is a guess: ESPN only lists the matchup's
    weeks, and the schedule only the days already played, so a one-week matchup is taken to run as long as the last one did and a
    longer one 7 days a week."""
    configured = data["settings"]["scheduleSettings"]["matchupPeriods"].get(str(period)) or []
    played: dict[int, set[int]] = {}
    for m in data.get("schedule", []):
        days = (m.get("home") or {}).get("pointsByScoringPeriod") or {}
        played.setdefault(m.get("matchupPeriodId"), set()).update(int(d) for d in days)
    before = played.get(period - 1) or set()
    start = min(played.get(period) or {max(before, default=0) + 1})
    if len(configured) > 1:
        length = 7 * len(configured)
        return list(range(start, start + length)), f"ESPN doesn't date matchup {period}; assuming its {len(configured)} weeks run {length} days"
    length = len(before) or 7
    return list(range(start, start + length)), f"ESPN doesn't list the days of week {period}; assuming it runs {length} days like the last one"


def _season_weeks(data: dict, week: int, next_days: list[int]) -> tuple[list[list[int]], int | None]:
    """The weeks after next until the fantasy season ends (playoffs included), as lists of scoring periods, and the index of the first
    playoff week among them (0 once the playoffs have started; None if the league has none). `week` is the last fantasy week of the
    current matchup and `next_days` the week after it. ESPN lists each matchup's weeks, so the season ends with the last one listed."""
    if not next_days:
        return [], None
    sched = data["settings"]["scheduleSettings"]
    periods = {int(k): v for k, v in (sched.get("matchupPeriods") or {}).items()}
    last = max((w for v in periods.values() for w in v), default=week)
    regular = sched.get("matchupPeriodCount") or max(periods, default=0)
    after = next_days[-1] + 1
    weeks = [list(range(after + 7 * i, after + 7 * i + 7)) for i in range(max(0, last - week - 1))]
    playoff_week = min(periods.get(regular + 1) or [0]) or None
    playoff_from = None if playoff_week is None or not weeks else max(0, playoff_week - (week + 2))
    return weeks, playoff_from


def _future_games(p: Player, status: str | None, has_date: bool, weeks: list[list[int]], games: dict[int, set[int]]) -> list[float]:
    """His expected games in each week after next: his team's games from his return day on, and for a player out with no return date,
    the first of those weeks at the odds he's back by then."""
    out = []
    for i, week in enumerate(weeks):
        n = sum(1 for d in week if d in games.get(p.team, ()) and d >= p.back_day)
        out.append(n * (OUT_NEXT_WEEK if i == 0 and status in OUT and not has_date else 1.0))
    return out


def streaming_plan(cfg: Config, league: str | None = None, today: int | None = None) -> dict:
    lg = pick_league(cfg, league)
    if lg.platform != "espn" or lg.sport != "nba":
        raise LookupError(f"{lg.name} isn't an ESPN basketball league; the streaming plan is for those")
    if not lg.my_team:
        raise LookupError("which team is yours? Set my_team for this league in config.yaml")
    league_obj = _connect(lg)
    season = lg.resolved_season()
    data = league_obj.espn_request.league_get(params={"view": ["mSettings", "mRoster", "mTeam", "mMatchupScore"]})
    me = next((t for t in data["teams"] if lg.my_team.lower() in (t.get("name") or f"{t.get('location', '')} {t.get('nickname', '')}").lower()), None)
    if me is None:
        me = next((t for t in league_obj.teams if lg.my_team.lower() in t.team_name.lower()), None)
        me = next((t for t in data["teams"] if me and t["id"] == me.team_id), None)
    if me is None:
        raise LookupError(f"no team matching {lg.my_team!r} in {lg.name}")

    period = (data.get("status") or {}).get("currentMatchupPeriod") or league_obj.currentMatchupPeriod
    first = today or data.get("scoringPeriodId") or league_obj.scoringPeriodId
    schedule = getattr(league_obj, "pro_schedule", {})
    days = _days_to_sunday(schedule, first)
    week_note = None
    this_week, last_week = _matchup_weeks(data, period, _week_number(schedule, first))
    if days is None:
        week_days, week_note = _week_days(data, period)
        days = [d for d in week_days if d >= first]
    elif last_week > this_week:  # a playoff round that runs two weeks: its acquisition limit covers both
        days += list(range(days[-1] + 1, days[-1] + 1 + 7 * (last_week - this_week)))

    games = {team: {int(d) for d in sched} for team, sched in schedule.items()}
    extra = (f"01{season}", f"02{season}")
    rows = [_parse(r, season) for r in _fetch_players(league_obj, season, limit=600, extra=extra)]
    roster = me["roster"]["entries"]
    matchup = _opponent(data, me, period)
    wanted = [e["playerId"] for t in ([me, matchup[0]] if matchup else [me]) for e in t["roster"]["entries"]]
    have = {r["id"] for r in rows}
    missing = [pid for pid in dict.fromkeys(wanted) if pid not in have]
    if missing:  # a deep bench player can sit outside the most-owned list
        rows += [_parse(r, season) for r in _fetch_players(league_obj, season, limit=len(missing), extra=extra, ids=missing)]
    for team in _settle(rows, games, first):  # today's games that are over are already in the score: don't count them again
        games[team] = games[team] - {first}
    injuries = _injury_feed()
    _apply_returns(rows, injuries or {}, schedule, first)
    everyone = _players(rows, first, days[-1] + 4 if days else None)  # next Thursday
    on_ir = {e["playerId"] for e in roster if e.get("lineupSlotId") == 13}
    mine = [e["playerId"] for e in roster if e["playerId"] in everyone and e["playerId"] not in on_ir]
    by_row = {r["id"]: r for r in rows}
    free = [p for pid, p in everyone.items() if by_row[pid]["owner"] == 0 and by_row[pid]["entry"] == "FREEAGENT"]  # on waivers = can't be added yet
    on_waivers = sorted((p for pid, p in everyone.items() if by_row[pid]["owner"] == 0 and by_row[pid]["entry"] == "WAIVERS"), key=lambda p: -p.value)[:5]

    ranked = sorted(everyone.values(), key=lambda p: -p.ppg)
    top = {p.id for p in ranked[:lg.keep_top]}
    protected: dict[int, str] = {pid: "top %d player" % lg.keep_top for pid in mine if pid in top}
    unmatched = []
    for name in lg.undroppable:
        hit = match(name, [everyone[pid] for pid in mine], lambda p: p.name)
        if hit:
            protected[hit[0].id] = "on your undroppable list"
        elif not match(name, [everyone[pid] for pid in on_ir if pid in everyone], lambda p: p.name):  # one on injured reserve is on the roster, just not droppable anyway
            unmatched.append(name)
    for pid in mine:
        if not by_row[pid]["droppable"]:
            protected[pid] = "ESPN won't allow dropping him"
    for pid in on_ir:
        protected[pid] = "injured reserve"

    slots = _slot_counts(data)
    limit = data["settings"].get("acquisitionSettings", {}).get("matchupAcquisitionLimit")
    notes = [week_note] if week_note else []
    if injuries is None:
        notes.append("Couldn't load ESPN's injury return dates, so injured players are judged on their status alone")
    if not limit or limit < 1:
        limit = DEFAULT_MOVES
        notes.append(f"ESPN didn't give the weekly acquisition limit; assuming {DEFAULT_MOVES}")
    limit = int(limit)
    totals = (me.get("transactionCounter") or {}).get("matchupAcquisitionTotals")
    if isinstance(totals, dict):
        used = int(totals.get(str(period), 0))  # a week with no acquisitions has no entry
    else:
        used = 0
        notes.append("couldn't read how many acquisitions you've used this week; assuming none")
    moves_left = max(0, limit - used)
    acq = data["settings"].get("acquisitionSettings", {})
    season_limit, season_left = acq.get("acquisitionLimit"), None
    if isinstance(season_limit, int) and season_limit > 0:  # -1: no limit for the season
        season_left = max(0, season_limit - int((me.get("transactionCounter") or {}).get("acquisitions") or 0))
        moves_left = min(moves_left, season_left)

    # An injured player on an active spot can go to an open injured-reserve spot: free, and it opens a roster spot.
    hurt = sorted((pid for pid in mine if by_row[pid]["status"] in IR_STATUSES and (by_row[pid].get("back") is None or by_row[pid]["back"] - first >= 7)),
                  key=lambda pid: -everyone[pid].ppg)  # someone back within a week isn't worth a trip to injured reserve
    to_ir = hurt[:max(0, _ir_slots(data) - len(on_ir))]
    # Someone on injured reserve due back this week comes off it on his return day. If a player on an active spot is out all week,
    # they trade places (both free): no drop needed, and the returning player's games count.
    last_day = days[-1] if days else first
    returning = sorted((pid for pid in on_ir if pid in everyone and by_row[pid].get("back") and first < by_row[pid]["back"] <= last_day),
                       key=lambda pid: by_row[pid]["back"])
    out_all_week = [pid for pid in hurt if pid not in to_ir and (by_row[pid].get("back") is None or by_row[pid]["back"] > last_day)]
    swaps = list(zip(returning, sorted(out_all_week, key=lambda pid: everyone[pid].ppg)))
    roster_players = [everyone[pid] for pid in mine if pid not in to_ir and pid not in {b for _, b in swaps}] + [everyone[a] for a, _ in swaps]
    unswapped = [pid for pid in returning if pid not in {a for a, _ in swaps}]
    open_spots = max(0, _bench_size(data) - (len(roster) - len(on_ir) - len(to_ir)))
    weekday = _first_weekday(schedule, first)
    reserve = min(lg.reserve_moves, moves_left) if weekday is not None and weekday < 3 else 0  # held back until Thursday
    next_days = list(range(days[-1] + 1, days[-1] + 8)) if days else []  # the next Monday to Sunday

    # The rest of the season. Nobody else streams, so the free-agent pool is deep every week: a roster spot is always worth at least
    # what the `limit`-th best healthy free agent scores (you can stream that level with the week's acquisitions). A player is worth
    # keeping for what he scores above that, over his remaining games.
    weeks, playoff_from = _season_weeks(data, last_week, next_days)
    replacement = replacement_level([p.ppg for p in free if not by_row[p.id]["status"]], limit)
    weights = future_week_weights(len(weeks), lg.lookahead, playoff_from, lg.long_term)
    # A streamed spot plays more than the average team (streamers are picked for their schedule), so that's the bar to clear.
    team_games = [[sum(1 for d in week if d in g) for g in games.values()] for week in weeks]
    streamed = [stream_games(t) for t in team_games]
    keeper = {p.id: keeper_value(p.ppg, replacement, _future_games(p, by_row[p.id]["status"], by_row[p.id].get("back") is not None, weeks, games),
                                 weights, streamed)
              for p in [everyone[pid] for pid in mine] + free}
    typical = sum(sum(t) / len(t) for t in team_games if t)
    bar = replacement * sum(streamed) / typical if typical else replacement  # replacement level per game, as a held player has to beat it
    # A season-long cap that can bind makes an acquisition worth something later, so each move must also beat that.
    move_cost = acquisition_cost(replacement, season_left, 2 + len(weeks), limit)
    if move_cost >= 1:
        notes.append(f"{season_left} acquisitions left for the season, fewer than the weekly limit allows: each move has to gain "
                     f"{move_cost:.0f}+ points (what an acquisition is worth in a later week)")
    # Head-to-head: only winning the week counts. Against this week's opponent, say how likely that is. The more lopsided it is, the less a
    # point this week can change the result, so this week's points count for less and the moves lean toward next week.
    lookahead, this_weight, versus = lg.lookahead, 1.0, None
    if matchup and days:
        opp, my_score, their_score = matchup
        mine_now = [Stint(p, days[0], days[-1]) for p in roster_players]
        theirs_now = [Stint(everyone[e["playerId"]], days[0], days[-1]) for e in opp["roster"]["entries"]
                      if e["playerId"] in everyone and e.get("lineupSlotId") != 13]
        my_expected, their_expected = week_total(mine_now, days, games, slots)[0], week_total(theirs_now, days, games, slots)[0]
        my_noise, their_noise = week_spread(mine_now, days, games, slots), week_spread(theirs_now, days, games, slots)
        my_sd, their_sd = side_spread(my_noise, my_expected), side_spread(their_noise, their_expected)
        mine_final, their_final = my_score + my_expected, their_score + their_expected
        win_now = win_chance(mine_final, their_final, my_sd, their_sd)
        this_weight = this_week_weight(mine_final, their_final, my_sd, their_sd)
    result = plan_moves(roster_players, free, days, games, slots, moves_left, set(protected), open_spots=open_spots,
                        next_days=next_days, lookahead=lookahead, reserve=reserve, reserve_gain=RESERVE_GAIN, this_weight=this_weight, keeper=keeper, move_cost=move_cost)
    if matchup and days:
        win_plan = win_chance(my_score + result["after"]["points"], their_final, side_spread(my_noise, result["after"]["points"]), their_sd)
        versus = {"opponent": opp.get("name") or f"{opp.get('location', '')} {opp.get('nickname', '')}".strip(), "score": {"you": my_score, "them": their_score},
                  "expected_final": {"you": round(my_score + my_expected), "them": round(their_score + their_expected), "you_with_plan": round(my_score + result["after"]["points"])},
                  "win_chance": {"now": round(win_now, 4), "with_plan": round(win_plan, 4)}, "decided": win_now >= DECIDED,
                  "this_week_weight": round(this_weight, 2)}
        if this_weight < 0.5:
            note = (f"You're a strong favourite this week ({win_now:.0%} to win), so extra points this week count for {this_weight:.0%} of what they would "
                    "in a toss-up: these moves lean toward next week")
            notes.append(note + (", and can wait until Sunday" if this_weight < 0.15 else ""))
    to_ir_names = [everyone[pid].name for pid in to_ir]
    real_open = max(0, _bench_size(data) - (len(roster) - len(on_ir)))  # roster spots that are open without moving anyone
    _tag_moves(result["moves"], first, real_open, to_ir_names)
    without_ir = None
    if any(m.get("via_ir") for m in result["moves"]):  # the plan leans on a spot that only exists once someone is on IR: say what to do if he can't go
        every = [everyone[pid] for pid in mine]
        other = plan_moves(every, free, days, games, slots, moves_left, set(protected), open_spots=real_open, next_days=next_days, lookahead=lookahead,
                           reserve=reserve, reserve_gain=RESERVE_GAIN, this_weight=this_weight, keeper=keeper, move_cost=move_cost)
        _tag_moves(other["moves"], first, real_open, [])
        without_ir = {"moves": other["moves"], "after": other["after"]}
        notes.append("The plan needs a roster spot that only exists once %s is on injured reserve: do that first (it's free, not an acquisition). "
                     "If ESPN won't let you, see the plan without it" % ", ".join(to_ir_names))
    held = min(reserve, moves_left - len(result["moves"]))
    if held > 0:
        notes.append(f"Holding {held} acquisition{'s' if held != 1 else ''} in reserve for an injury: no other move gains {RESERVE_GAIN:.0f}+ points yet (it opens up on Thursday)")
    if result["moves"]:
        notes.append("Make today's moves before the day's first game starts: ESPN locks adds and drops then (lineup spots lock game by game). "
                     "The plan assumes you set your best lineup every day. Check the later moves again on their day: injuries and form change")
    waiver_hours = data["settings"].get("acquisitionSettings", {}).get("waiverHours")
    if waiver_hours and any(m["drop"] for m in result["moves"]):
        notes.append(f"Anyone you drop goes on waivers for {waiver_hours} hours, so you can't get him back this week")
    remaining = lambda p: sum(1 for d in days if d in games.get(p.team, ()) and d >= p.back_day)
    names = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    role = roles({pid: everyone[pid].ppg for pid in mine}, replacement, bar, limit, set(protected))
    return {
        "league": lg.name, "team": lg.my_team, "week": period, "days_left": len(days), "first_day": days[0] if days else None,
        "day_labels": {} if weekday is None else {str(d): names[(weekday + d - first) % 7] for d in days},
        "acquisitions": {"limit": limit, "used": used, "left": moves_left},
        "before": result["before"], "after": result["after"], "moves": result["moves"],
        "roster": [{"name": p.name, "games_left": remaining(p), "value": round(p.value, 1), "form": round(p.ppg, 1),
                    "tier": role[p.id], "keeper": round(keeper.get(p.id, 0.0), 1),
                    "protected": protected.get(p.id), "notes": list(p.reasons) + (["move to injured reserve first"] if p.id in to_ir else [])}
                   for p in sorted((everyone[pid] for pid in mine), key=lambda p: -p.value)],
        "best_free_agents": [{"name": p.name, "games_left": remaining(p), "value": round(p.value, 1), "form": round(p.ppg, 1),
                              "tier": tier(p.ppg, replacement), "keeper": round(keeper.get(p.id, 0.0), 1), "notes": list(p.reasons)}
                             for p in sorted((p for p in free if remaining(p)), key=lambda p: -p.value * remaining(p))[:10]],
        "keepers_available": [{"name": p.name, "form": round(p.ppg, 1), "keeper": round(keeper.get(p.id, 0.0), 1), "notes": list(p.reasons)}
                              for p in sorted((p for p in free if tier(p.ppg, replacement) == "core"), key=lambda p: -p.ppg)[:5]],
        "long_term": {"replacement": round(replacement, 1), "bar": round(bar, 1), "weeks_after_next": len(weeks),
                      "playoff_weeks": 0 if playoff_from is None else len(weeks) - playoff_from, "weight": lg.long_term,
                      "season_acquisitions_left": season_left, "acquisition_cost": round(move_cost, 1)},
        "on_waivers": [{"name": p.name, "value": round(p.value, 1)} for p in on_waivers],
        "reserve": {"held": max(held, 0), "min_gain": RESERVE_GAIN}, "lookahead": lookahead, "matchup": versus,
        "ir_moves": [{"name": everyone[pid].name, "status": by_row[pid]["status"]} for pid in to_ir], "without_ir": without_ir,
        "ir_swaps": [{"activate": everyone[a].name, "to_ir": everyone[b].name, "day": by_row[a]["back"]} for a, b in swaps],
        "ir_returning_needs_spot": [{"name": everyone[pid].name, "day": by_row[pid]["back"]} for pid in unswapped],
        "undroppable_not_found": unmatched, "notes": notes,
    }


def _dropped(move: dict) -> str:
    if move["drop"]:
        return move["drop"]
    return ("nobody, once %s is on injured reserve (that frees a spot)" % ", ".join(move["via_ir"])) if move.get("via_ir") else "nobody (open spot)"


def format_plan(plan: dict) -> str:
    a, b, acq = plan["after"], plan["before"], plan["acquisitions"]
    lines = [f"{plan['league']}: week {plan['week']}, {plan['days_left']} scoring days left, {acq['left']} of {acq['limit']} acquisitions left"]
    lines.append("Your lineups as they are: %d games, ~%d pts. With the plan: %d games, ~%d pts. (Next week: ~%d pts, or ~%d with the plan.)"
                 % (b["games"], b["points"], a["games"], a["points"], b["next_points"], a["next_points"]))
    mu = plan.get("matchup")
    if mu:
        lines.append("This week vs %s: %g to %g now. Expected final: you %d, them %d. Chance you win: %s%% (%s%% with the plan)." % (
            mu["opponent"], mu["score"]["you"], mu["score"]["them"], mu["expected_final"]["you"], mu["expected_final"]["them"],
            *(">99" if c >= 0.995 else "<1" if c <= 0.005 else "%.0f" % (100 * c) for c in (mu["win_chance"]["now"], mu["win_chance"]["with_plan"]))))
    if plan.get("ir_moves"):
        lines.append("First, move to injured reserve (free, not an acquisition; it opens a roster spot): " + ", ".join(m["name"] for m in plan["ir_moves"]))
    for sw in plan.get("ir_swaps", []):
        day = plan["day_labels"].get(str(sw["day"])) or f"day {sw['day']}"
        lines.append(f"On {day}, when {sw['activate']} is back: activate him and move {sw['to_ir']} (out all week) to his injured-reserve spot. "
                     "Free, and the plan counts his games")
    for r in plan.get("ir_returning_needs_spot", []):
        day = plan["day_labels"].get(str(r["day"])) or f"day {r['day']}"
        lines.append(f"{r['name']} is due off injured reserve on {day} and nobody on your roster is out all week to swap with: "
                     "activating him will take a drop (not counted here)")
    if not plan["moves"]:
        lines.append("No move beats your current roster by enough to be worth an acquisition.")
    for when, title in (("today", "Do today"), ("later", "Later this week (check again that day)")):
        moves = [m for m in plan["moves"] if m["when"] == when]
        if moves:
            lines.append(title + ":")
        for m in moves:
            why = f" ({'; '.join(m['reasons'])})" if m["reasons"] else ""
            day = plan["day_labels"].get(str(m["day"]))
            long_term = f", {m['long_term_points']:+} long term" if m.get("long_term_points") else ""
            lines.append(f"  {day + ' (day ' + str(m['day']) + ')' if day else 'Day ' + str(m['day'])}: add {m['add']}{why}, drop {_dropped(m)}: "
                         f"{m['points']:+} pts this week, {m['next_week_points']:+} next week{long_term}, {m['games']:+d} games")
    if plan.get("without_ir"):
        lines.append("If ESPN won't let you use injured reserve (or you'd rather not), the plan without it:")
        for m in plan["without_ir"]["moves"]:
            day = plan["day_labels"].get(str(m["day"]))
            lines.append(f"  {day or 'Day ' + str(m['day'])}: add {m['add']}, drop {_dropped(m)}: {m['points']:+} pts this week, {m['next_week_points']:+} next week")
    lt = plan.get("long_term")
    if lt:
        lines.append(f"Replacement level: {lt['replacement']:g} pts a game from the free-agent pool, {lt['bar']:g} once a streamed spot's extra games count. Against that:")
        for name, title in (("core", "Core, keep"), ("bubble", "Bubble, keep unless a move clearly pays"), ("stream", "Stream spots, churn these every week")):
            who = [r["name"] + (f" ({r['keeper']:g} long term)" if r["keeper"] else "") for r in plan["roster"] if r.get("tier") == name]
            if who:
                lines.append(f"  {title}: " + ", ".join(who))
        if plan.get("keepers_available"):
            lines.append("Free agents worth keeping, not just streaming: " + ", ".join(
                f"{p['name']} ({p['form']:g} a game" + "".join(f", {n}" for n in p["notes"] if n.startswith(("out until", "expected back"))) + ")"
                for p in plan["keepers_available"]))
    lines.append("Best free agents this week: " + ", ".join(f"{p['name']} ({p['games_left']}g, {p['value']})" for p in plan["best_free_agents"]))
    if plan["on_waivers"]:
        lines.append("On waivers (can't be added yet): " + ", ".join(f"{p['name']} ({p['value']})" for p in plan["on_waivers"]))
    kept = [f"{p['name']} ({p['protected']})" for p in plan["roster"] if p["protected"]]
    if kept:
        lines.append("Never dropped: " + ", ".join(kept))
    if plan["undroppable_not_found"]:
        lines.append("Not on your roster, so ignored: " + ", ".join(plan["undroppable_not_found"]))
    lines += [f"Note: {n}" for n in plan["notes"]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="This week's add/drop plan for an ESPN basketball league")
    p.add_argument("--league", help="league name (or a unique part of it)")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--json", action="store_true", help="print the raw data")
    args = p.parse_args(argv)
    plan = streaming_plan(load_config(args.config), args.league)
    print(json.dumps(plan, indent=2) if args.json else format_plan(plan))


if __name__ == "__main__":
    main()
