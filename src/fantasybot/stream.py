"""The weekly streaming plan for an ESPN basketball league: who to add and drop with this week's acquisitions.

Reads ESPN's own last-7 and last-15 day points and minutes (already scored with the league's rules), its projection, the NBA
schedule, injuries and your roster, then picks the moves that earn the most points that count this week and next (see
analysis/streaming.py). It only recommends: you make the moves in the ESPN app. No AI is used.

    .venv/bin/fantasy-stream --league "ESPN Basketball"          (add --json for the raw data)
"""

from __future__ import annotations

import argparse
import json

from .analysis.names import match
from .analysis.streaming import (BIG_MINUTES, DECIDED, MAX_MINUTES, OUT, OUT_NEXT_WEEK, SHORT_GAME, Player, Stint, back_from_injury, expected_minutes,
                                 game_spread, minutes_gained, plan_moves, play_prob, points_per_minute, side_spread, this_week_weight, week_spread,
                                 week_total, win_chance)
from .config import Config, LeagueConfig, load_config
from .nba import _fetch_players
from .services import make_provider
from .trade import pick_league

DEFAULT_MOVES = 4
IR_STATUSES = {"OUT", "INJURY_RESERVE"}  # a player with one of these can be moved to an injured-reserve spot
RESERVE_GAIN = 25.0  # until Thursday, a move must gain this many points to use up the last acquisitions held in reserve
NOT_SLOTS = ("BE", "IR", "")

_connections: dict[str, object] = {}  # one ESPN connection per league (setting it up takes ~3s); only its NBA schedule is read from it


def _connect(lg: LeagueConfig):
    if lg.name not in _connections:
        _connections[lg.name] = make_provider(lg).league
    return _connections[lg.name]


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


def _players(rows: list[dict]) -> dict[int, Player]:
    """Everyone's expected points per game: rate x minutes (more when teammates are out) x the odds he plays; and the same for next week."""
    out_by_team: dict[int, list[tuple[int, str, float, frozenset]]] = {}
    mates_by_team: dict[int, list[tuple[int, float, frozenset]]] = {}
    for r in rows:
        if r["status"] in OUT:
            if r["mins"] >= BIG_MINUTES:
                out_by_team.setdefault(r["team"], []).append((r["id"], r["name"], r["mins"], r["slots"]))
        else:
            mates_by_team.setdefault(r["team"], []).append((r["id"], r["mins"], r["slots"]))
    players = {}
    for r in rows:
        gains = [] if r["status"] in OUT else minutes_gained(r["id"], out_by_team.get(r["team"], []), mates_by_team.get(r["team"], []))
        extra = sum(g for _, g in gains)
        reasons = []
        if r["mins"] - r["season_mpg"] >= 3 and r["season_mpg"]:
            reasons.append("minutes up: %.0f lately vs %.0f this season" % (r["mins"], r["season_mpg"]))
            extra /= 2  # his recent games already show part of the change
        mins = max(r["mins"], min(MAX_MINUTES, r["mins"] + extra))
        if mins - r["mins"] >= 1:
            reasons.append("teammate out: %s (+%.0f min)" % (", ".join(n for n, _ in gains), mins - r["mins"]))
        if r["injury_note"] and r["status"] not in OUT:
            reasons.append(r["injury_note"])
        if r["status"]:
            reasons.append(r["status"].replace("_", " ").lower())
        usual = r["rate"] * r["mins"]
        players[r["id"]] = Player(r["id"], r["name"], r["team"], r["slots"], r["rate"] * mins * play_prob(r["status"]), usual, tuple(reasons),
                                  usual * (OUT_NEXT_WEEK if r["status"] in OUT else 1.0), game_spread(r["points_logs"], usual))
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


def _bench_size(settings: dict) -> int:
    """How many players fit on the roster, not counting injured-reserve spots."""
    from espn_api.basketball.constant import POSITION_MAP

    counts = settings["settings"]["rosterSettings"]["lineupSlotCounts"]
    return sum(n for k, n in counts.items() if POSITION_MAP.get(int(k)) != "IR")


def _first_weekday(schedule: dict, first: int) -> int | None:
    """Weekday (Monday = 0) of scoring period `first`, found by dating it from the NBA schedule. Days are Eastern time, which is how
    ESPN cuts them. None if the schedule has no dates."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    dated = {}
    for sched in schedule.values():
        for d, games in sched.items():
            if games and games[0].get("date"):
                dated.setdefault(int(d), games[0]["date"])
    if not dated:
        return None
    near = min(dated, key=lambda d: (abs(d - first), d))  # a period with games, close to today (an off-day has no game to date it)
    return (datetime.fromtimestamp(dated[near] / 1000, ZoneInfo("America/New_York")).date() + timedelta(days=first - near)).weekday()


def _days_to_sunday(schedule: dict, first: int) -> list[int] | None:
    """Scoring periods from `first` through that week's Sunday: the fantasy week runs Monday to Sunday."""
    weekday = _first_weekday(schedule, first)
    return None if weekday is None else list(range(first, first + 7 - weekday))


def _week_days(data: dict, period: int) -> tuple[list[int], str | None]:
    """The scoring periods (days) of a matchup week, and a note when the end is a guess. A league that sets its weeks up properly lists
    them in its settings; ESPN often doesn't (one day each), and then the schedule only lists the days already played, so the week
    is taken to run as long as the last one."""
    configured = data["settings"]["scheduleSettings"]["matchupPeriods"].get(str(period)) or []
    if len(configured) > 1:
        return sorted(configured), None
    played: dict[int, set[int]] = {}
    for m in data.get("schedule", []):
        days = (m.get("home") or {}).get("pointsByScoringPeriod") or {}
        played.setdefault(m.get("matchupPeriodId"), set()).update(int(d) for d in days)
    before = played.get(period - 1) or set()
    start = min(played.get(period) or {max(before, default=0) + 1})
    length = len(before) or 7
    return list(range(start, start + length)), f"ESPN doesn't list the days of week {period}; assuming it runs {length} days like the last one"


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
    if days is None:
        week_days, week_note = _week_days(data, period)
        days = [d for d in week_days if d >= first]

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
    everyone = _players(rows)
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
        else:
            unmatched.append(name)
    for pid in mine:
        if not by_row[pid]["droppable"]:
            protected[pid] = "ESPN won't allow dropping him"
    for pid in on_ir:
        protected[pid] = "injured reserve"

    slots = _slot_counts(data)
    limit = data["settings"].get("acquisitionSettings", {}).get("matchupAcquisitionLimit")
    notes = [week_note] if week_note else []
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

    # An injured player on an active spot can go to an open injured-reserve spot: free, and it opens a roster spot.
    hurt = sorted((pid for pid in mine if by_row[pid]["status"] in IR_STATUSES), key=lambda pid: -everyone[pid].ppg)
    to_ir = hurt[:max(0, _ir_slots(data) - len(on_ir))]
    roster_players = [everyone[pid] for pid in mine if pid not in to_ir]
    open_spots = max(0, _bench_size(data) - (len(roster) - len(on_ir) - len(to_ir)))
    weekday = _first_weekday(schedule, first)
    reserve = min(lg.reserve_moves, moves_left) if weekday is not None and weekday < 3 else 0  # held back until Thursday
    next_days = list(range(days[-1] + 1, days[-1] + 8)) if days else []  # the next Monday to Sunday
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
                        next_days=next_days, lookahead=lookahead, reserve=reserve, reserve_gain=RESERVE_GAIN, this_weight=this_weight)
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
    for m in result["moves"]:
        m["when"] = "today" if m["day"] == first else "later"
    held = min(reserve, moves_left - len(result["moves"]))
    if held > 0:
        notes.append(f"Holding {held} acquisition{'s' if held != 1 else ''} in reserve for an injury: no other move gains {RESERVE_GAIN:.0f}+ points yet (it opens up on Thursday)")
    if result["moves"]:
        notes.append("Make today's moves before the day's first game starts: ESPN locks adds and drops then (lineup spots lock game by game). "
                     "The plan assumes you set your best lineup every day. Check the later moves again on their day: injuries and form change")
    waiver_hours = data["settings"].get("acquisitionSettings", {}).get("waiverHours")
    if waiver_hours and any(m["drop"] for m in result["moves"]):
        notes.append(f"Anyone you drop goes on waivers for {waiver_hours} hours, so you can't get him back this week")
    remaining = lambda p: sum(1 for d in days if d in games.get(p.team, ()))
    names = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    return {
        "league": lg.name, "team": lg.my_team, "week": period, "days_left": len(days), "first_day": days[0] if days else None,
        "day_labels": {} if weekday is None else {str(d): names[(weekday + d - first) % 7] for d in days},
        "acquisitions": {"limit": limit, "used": used, "left": moves_left},
        "before": result["before"], "after": result["after"], "moves": result["moves"],
        "roster": [{"name": p.name, "games_left": remaining(p), "value": round(p.value, 1), "form": round(p.ppg, 1),
                    "protected": protected.get(p.id), "notes": list(p.reasons)} for p in sorted(roster_players, key=lambda p: -p.value)],
        "best_free_agents": [{"name": p.name, "games_left": remaining(p), "value": round(p.value, 1), "form": round(p.ppg, 1), "notes": list(p.reasons)}
                             for p in sorted((p for p in free if remaining(p)), key=lambda p: -p.value * remaining(p))[:10]],
        "on_waivers": [{"name": p.name, "value": round(p.value, 1)} for p in on_waivers],
        "reserve": {"held": max(held, 0), "min_gain": RESERVE_GAIN}, "lookahead": lookahead, "matchup": versus,
        "ir_moves": [{"name": everyone[pid].name, "status": by_row[pid]["status"]} for pid in to_ir],
        "undroppable_not_found": unmatched, "notes": notes,
    }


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
    if not plan["moves"]:
        lines.append("No move beats your current roster by enough to be worth an acquisition.")
    for when, title in (("today", "Do today"), ("later", "Later this week (check again that day)")):
        moves = [m for m in plan["moves"] if m["when"] == when]
        if moves:
            lines.append(title + ":")
        for m in moves:
            why = f" ({'; '.join(m['reasons'])})" if m["reasons"] else ""
            day = plan["day_labels"].get(str(m["day"]))
            lines.append(f"  {day + ' (day ' + str(m['day']) + ')' if day else 'Day ' + str(m['day'])}: add {m['add']}{why}, drop {m['drop'] or 'nobody (open spot)'}: "
                         f"{m['points']:+} pts this week, {m['next_week_points']:+} next week, {m['games']:+d} games")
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
