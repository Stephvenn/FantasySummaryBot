"""The daily briefing for an ESPN basketball league: today's add/drop plan, then the title race and what to do about it.

    .venv/bin/fantasy-daily --league "ESPN Basketball"          # today's moves, your odds, trade ideas, players to stash, schedules
    .venv/bin/fantasy-daily --league "ESPN Basketball" --json   # the same as data
    .venv/bin/fantasy-daily --no-trades                         # skip the trade search (a few seconds)

The title race (analysis/title_race.py) plays the rest of the season out thousands of times from every team's roster: its best daily
lineups in each remaining week and playoff round (from the NBA schedule, each player's normal output and his return date), scaled to
what teams actually score, plus what streaming adds for the teams that stream. Trade ideas are consolidation deals (two or three of
your players for one star) that the other manager would look at and that leave his team no worse by his own measure, ranked by how
much they raise your chance of winning the league. They lean on your streaming: a spot you free up is filled from the wire.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import statistics

from .analysis import title_race as tr
from .analysis.names import match
from .analysis.streaming import CORE_MARGIN, Player, Stint, replacement_level, week_total
from .config import Config, LeagueConfig, load_config
from .nba import _fetch_players
from . import stream as _stream
from .stream import IR_STATUSES, _apply_returns, _first_weekday, _parse, _players, _settle, _slot_counts, format_plan, streaming_plan
from .trade import pick_league

STREAMER = 2.0  # acquisitions a week that make a team a streamer (its scores then run above its roster's)
NO_DATE_OUT = 7  # days a player out with no return date is assumed to miss
TRADE_EVALS = 150  # offers whose rosters are worked out in full
TRADE_SIMS = 8  # of those, the best for you are played out in the title race
SHOW_TRADES = 5


def _name(t: dict) -> str:
    return t.get("name") or f"{t.get('location', '')} {t.get('nickname', '')}".strip()


def _week_span(week: int, day_one: int) -> list[int]:
    """The scoring periods (days) of fantasy week `week`: weeks run Monday to Sunday, and week 1 starts on day 1, the season's first
    day (weekday `day_one`, Monday = 0)."""
    start = 1 if week == 1 else 7 * (week - 1) - day_one + 1
    return list(range(start, 7 * week - day_one + 1))


def _abbr(team: int) -> str:
    from espn_api.basketball.constant import PRO_TEAM_MAP

    return PRO_TEAM_MAP.get(team, str(team))


def _world(lg: LeagueConfig) -> dict:
    """Everything the season needs from ESPN: the league, every player's expected output and return date, the NBA schedule."""
    league_obj = _stream._connect(lg)  # looked up on the module, so the plan and the season share one connection (and tests can stub it)
    season = lg.resolved_season()
    data = league_obj.espn_request.league_get(params={"view": ["mSettings", "mRoster", "mTeam", "mMatchupScore", "mMatchup", "mStandings"]})
    first = data.get("scoringPeriodId") or league_obj.scoringPeriodId
    schedule = getattr(league_obj, "pro_schedule", {})
    games = {team: {int(d) for d in sched} for team, sched in schedule.items()}
    extra = (f"01{season}", f"02{season}")
    rows = [_parse(r, season) for r in _fetch_players(league_obj, season, limit=700, extra=extra)]
    have = {r["id"] for r in rows}
    missing = [e["playerId"] for t in data["teams"] for e in t["roster"]["entries"] if e["playerId"] not in have]
    if missing:
        rows += [_parse(r, season) for r in _fetch_players(league_obj, season, limit=len(missing), extra=extra, ids=missing)]
    _settle(rows, games, first)
    _apply_returns(rows, _stream._injury_feed() or {}, schedule, first)
    weekday = _first_weekday(schedule, first)
    return {"data": data, "rows": {r["id"]: r for r in rows}, "players": _players(rows, first, first + 7), "games": games, "first": first,
            "day_one": 0 if weekday is None else (weekday - (first - 1)) % 7, "slots": _slot_counts(data)}


def _future(p: Player, row: dict, first: int) -> Player:
    """A player as he'll be in later weeks: his normal output, from his return day on."""
    back = p.back_day or (first + NO_DATE_OUT if row["status"] in IR_STATUSES else 0)
    return dataclasses.replace(p, value=p.ppg, next_value=p.ppg, back_day=back)


def _season(w: dict, lg: LeagueConfig, my_gain_now: float = 0.0) -> dict:
    """The league as the title race sees it, with everything needed to try trades on it."""
    data, rows, players, games, first, slots = w["data"], w["rows"], w["players"], w["games"], w["first"], w["slots"]
    sched = data["settings"]["scheduleSettings"]
    periods = {int(k): sorted(v) for k, v in (sched.get("matchupPeriods") or {}).items()}
    regular = sched.get("matchupPeriodCount") or max(periods, default=0)
    period = (data.get("status") or {}).get("currentMatchupPeriod") or 1
    days_of = {m: [d for wk in weeks for d in _week_span(wk, w["day_one"])] for m, weeks in periods.items()}
    rest_now = [d for d in days_of.get(period, []) if d >= first]
    limit = int(data["settings"].get("acquisitionSettings", {}).get("matchupAcquisitionLimit") or 4)
    me = next((t for t in data["teams"] if lg.my_team and lg.my_team.lower() in _name(t).lower()), None)
    if me is None:
        raise LookupError(f"no team matching {lg.my_team!r} in {lg.name}")

    rosters = {t["id"]: [e["playerId"] for e in t["roster"]["entries"] if e["playerId"] in players] for t in data["teams"]}
    future = {pid: _future(p, rows[pid], first) for pid, p in players.items()}
    reg_periods = [m for m in sorted(periods) if period < m <= regular]
    po_periods = [m for m in sorted(periods) if m > regular]

    def strength(pids: list[int]) -> tuple[dict[int, float], list[float]]:
        stints = [Stint(future[p], 0, 10 ** 6) for p in pids]
        return ({m: week_total(stints, days_of[m], games, slots)[0] for m in reg_periods},
                [week_total(stints, days_of[m], games, slots)[0] for m in po_periods])

    done = [m for m in sorted(periods) if m < period]
    actual: dict[int, list[float]] = {t["id"]: [] for t in data["teams"]}
    current: list[tuple[int, int]] = []
    score_now: dict[int, float] = {}
    schedule: list[tuple[int, int, int]] = []
    for m in data.get("schedule", []):
        h, a = (m.get("home") or {}), (m.get("away") or {})
        mp = m.get("matchupPeriodId")
        if not a.get("teamId"):
            continue
        if mp in done:
            for side in (h, a):
                actual[side["teamId"]].append(float(side.get("totalPoints") or 0.0))
        elif mp == period and period <= regular:
            current.append((h["teamId"], a["teamId"]))
            score_now[h["teamId"]], score_now[a["teamId"]] = float(h.get("totalPoints") or 0.0), float(a.get("totalPoints") or 0.0)
        elif mp in reg_periods:
            schedule.append((mp, h["teamId"], a["teamId"]))

    rate = {t["id"]: ((t.get("transactionCounter") or {}).get("acquisitions") or 0) / max(1, len(done)) for t in data["teams"]}
    base = {tid: strength(pids) for tid, pids in rosters.items()}
    model_week = {tid: statistics.mean(b[0].values()) for tid, b in base.items() if b[0]}
    streamers = {t for t, r in rate.items() if r >= STREAMER}
    ratio = tr.calibrate(actual, model_week, streamers)
    # What a streamer's acquisitions are worth: its scores so far over its roster's, per acquisition (none for one whose moves don't show).
    per_acq = {t: tr.acquisition_worth(actual.get(t, []), ratio * model_week.get(t, 0.0), rate[t]) if t in streamers or t == me["id"] else 0.0
               for t in rate}
    future_rate = dict(rate)
    future_rate[me["id"]] = float(limit)  # you use every acquisition from here (the briefing tells you to)

    def bonus(tid: int, weeks: int = 1) -> float:
        return per_acq[tid] * min(limit, future_rate[tid] * weeks)

    def team(tid: int, strengths, pids: list[int]) -> tr.Team:
        t = next(x for x in data["teams"] if x["id"] == tid)
        rec = t.get("record", {}).get("overall", {})
        weeks, rounds = strengths
        now = None
        if tid in score_now:
            stints = [Stint(players[p], first, 10 ** 6) for p in pids if not rows[p]["status"] or players[p].back_day]
            rest = week_total(stints, rest_now, games, slots)[0] if rest_now else 0.0
            share = len(rest_now) / max(1, len(days_of.get(period, [])))
            now = score_now[tid] + ratio * rest + bonus(tid) * share + (my_gain_now if tid == me["id"] else 0.0)
        return tr.Team(tid, _name(t), (rec.get("wins") or 0) + 0.5 * (rec.get("ties") or 0), float(rec.get("pointsFor") or 0.0),
                       {m: ratio * v + bonus(tid) for m, v in weeks.items()},
                       [ratio * v + bonus(tid, len(periods[m])) for v, m in zip(rounds, po_periods)], now)

    teams = {tid: team(tid, base[tid], rosters[tid]) for tid in rosters}
    season = tr.Season(teams, schedule, current, int(sched.get("playoffTeamCount") or 0), bool(sched.get("playoffReseed")))
    return {"season": season, "me": me["id"], "rosters": rosters, "strength": strength, "team": team, "base": base, "ratio": ratio,
            "rate": rate, "per_acquisition": per_acq[me["id"]], "limit": limit, "period": period, "regular": regular, "periods": periods, "po_periods": po_periods,
            "days_of": days_of, "reg_periods": reg_periods}


def _trades(w: dict, s: dict, replacement: float, odds0: dict, sims: int) -> list[dict]:
    """The consolidation deals that raise your title odds the most, among those the other manager would plausibly take."""
    rows, players, games, first = w["rows"], w["players"], w["games"], w["first"]
    me, rosters, season = s["me"], s["rosters"], s["season"]
    data = w["data"]
    active = {t["id"] for t in data["teams"] if ((t.get("transactionCounter") or {}).get("acquisitions") or 0) + ((t.get("transactionCounter") or {}).get("trades") or 0) > 0}
    out_days = lambda pid: max(0, players[pid].back_day - first) if players[pid].back_day else 0  # noqa: E731
    owned = {pid for pids in rosters.values() for pid in pids}
    wire = sorted((p for pid, p in players.items() if pid not in owned and rows[pid]["owner"] == 0 and rows[pid]["entry"] == "FREEAGENT" and not rows[pid]["status"]),
                  key=lambda p: -p.ppg)
    mine = {pid: (players[pid].ppg, out_days(pid)) for pid in rosters[me] if players[pid].ppg >= replacement - 1}
    theirs = {tid: {pid: (players[pid].ppg, out_days(pid)) for pid in pids} for tid, pids in rosters.items() if tid != me and tid in active}
    reg_days = [d for m in s["reg_periods"] for d in s["days_of"][m]]
    round_days = [set(s["days_of"][m]) for m in s["po_periods"]]
    round_games = lambda pid: [sum(1 for d in r if d in games.get(players[pid].team, ()) and d >= players[pid].back_day) for r in round_days]  # noqa: E731
    po_days = [d for m in s["po_periods"] for d in s["days_of"][m]]

    def worth(p: Player) -> float:  # a rough season value for ranking offers: playoff games count most
        back = p.back_day
        g = lambda days: sum(1 for d in days if d in games.get(p.team, ()) and d >= back)  # noqa: E731
        return p.ppg * (0.3 * g(reg_days) + g(po_days))

    fill_worth = statistics.mean(worth(p) for p in wire[:4]) if wire else 0.0
    quick = lambda o: worth(players[o.get]) + (len(o.give) - 1) * fill_worth - sum(worth(players[p]) for p in o.give)  # noqa: E731
    found = tr.offers(mine, theirs, replacement + 10, quick=quick)
    found = sorted(found, key=quick, reverse=True)[:TRADE_EVALS]
    total = lambda st: s["ratio"] * (sum(st[0].values()) + sum(st[1]))  # noqa: E731
    scored = []
    for o in found:
        fills = [p.id for p in wire[:len(o.give) - 1]]
        new_me = [p for p in rosters[me] if p not in o.give] + [o.get] + fills
        new_them = sorted([p for p in rosters[o.partner] if p != o.get] + list(o.give), key=lambda p: -players[p].ppg)[:len(rosters[o.partner])]
        sm, st = s["strength"](new_me), s["strength"](new_them)
        their_change = total(st) - total(s["base"][o.partner])
        if their_change < tr.THEIR_LOSS_LIMIT:
            continue
        mine_po = s["ratio"] * (sum(sm[1]) - sum(s["base"][me][1]))
        mine_reg = s["ratio"] * (sum(sm[0].values()) - sum(s["base"][me][0].values()))
        scored.append((mine_po + 0.3 * mine_reg, o, new_me, new_them, sm, st, their_change, mine_reg, mine_po, fills))
    scored.sort(key=lambda x: -x[0])
    results = []
    for _, o, new_me, new_them, sm, st, their_change, mine_reg, mine_po, fills in scored[:TRADE_SIMS]:
        teams = dict(season.teams)
        teams[me] = s["team"](me, sm, new_me)
        teams[o.partner] = s["team"](o.partner, st, new_them)
        odds = tr.simulate(dataclasses.replace(season, teams=teams), n=sims)
        # Without the trade you could still let the same players go for the wire: the trade is only worth what it adds over that.
        no_trade = [p for p in rosters[me] if p not in o.give] + [q.id for q in wire[:len(o.give)]]
        alone = tr.simulate(dataclasses.replace(season, teams={**season.teams, me: s["team"](me, s["strength"](no_trade), no_trade)}), n=sims)
        bar = max(odds0[me].title, alone[me].title)
        star = players[o.get]
        results.append({
            "trade_value": round(odds[me].title - bar, 3), "wire_instead": round(alone[me].title, 3),
            "partner": season.teams[o.partner].name, "get": star.name, "get_ppg": round(star.ppg, 1),
            "get_note": next((r for r in star.reasons if r.startswith(("out until", "expected back"))), None),
            "playoff_games": {"his": round_games(o.get), "yours_average": [round(sum(x) / len(o.give), 1) for x in zip(*(round_games(p) for p in o.give))]},
            "give": [players[p].name for p in o.give], "give_ppg": [round(players[p].ppg, 1) for p in o.give],
            "fill_from_wire": [players[p].name for p in fills],
            "title": round(odds[me].title, 3), "title_change": round(odds[me].title - odds0[me].title, 3), "bye": round(odds[me].bye, 3),
            "their_title": [round(odds0[o.partner].title, 3), round(odds[o.partner].title, 3)],
            "points": {"regular_season": round(mine_reg), "playoffs": round(mine_po), "theirs": round(their_change)},
        })
    results.sort(key=lambda r: -r["trade_value"])
    seen, shown = set(), []
    for r in results:
        if (r["partner"], r["get"]) in seen or r["trade_value"] <= 0.01:
            continue
        seen.add((r["partner"], r["get"]))
        shown.append(r)
    inactive = [season.teams[t].name for t in rosters if t != me and t not in active]
    return shown[:SHOW_TRADES], inactive


def briefing(cfg: Config, league: str | None = None, trades: bool = True, sims: int = 4000) -> dict:
    lg = pick_league(cfg, league)
    plan = streaming_plan(cfg, lg.name)
    w = _world(lg)
    rows, players, games, first = w["rows"], w["players"], w["games"], w["first"]
    gain_now = (plan["after"]["points"] - plan["before"]["points"]) if plan.get("after") else 0.0
    s = _season(w, lg, gain_now)
    season, me = s["season"], s["me"]
    replacement = plan.get("long_term", {}).get("replacement") or replacement_level(
        [p.ppg for pid, p in players.items() if rows[pid]["owner"] == 0 and not rows[pid]["status"]], s["limit"])
    out: dict = {"league": lg.name, "team": season.teams[me].name, "streaming": plan, "calibration": round(s["ratio"], 2),
                 "per_acquisition": round(s["per_acquisition"], 1)}

    if season.playoff_teams and s["period"] <= s["regular"]:
        odds = tr.simulate(season, n=sims)
        out["odds"] = [{"team": season.teams[t].name, "you": t == me, "playoffs": round(o.playoffs, 3), "bye": round(o.bye, 3), "title": round(o.title, 3),
                        "seed": round(o.seed, 1), "record_wins": season.teams[t].wins} for t, o in sorted(odds.items(), key=lambda x: -x[1].title)]
        if trades:
            out["trades"], out["inactive_managers"] = _trades(w, s, replacement, odds, sims)
    else:
        out["odds"] = None

    # Players worth stashing: free agents who'd be core once healthy, with the day they're due back.
    data = w["data"]
    me_t = next(t for t in data["teams"] if t["id"] == me)
    ir_slots = int(data["settings"]["rosterSettings"]["lineupSlotCounts"].get("13", 0))
    on_ir = [e["playerId"] for e in me_t["roster"]["entries"] if e.get("lineupSlotId") == 13]
    stash = []
    for pid, p in players.items():
        r = rows[pid]
        if r["owner"] or r["status"] not in IR_STATUSES or p.ppg < replacement + CORE_MARGIN:
            continue
        stash.append({"name": p.name, "ppg": round(p.ppg, 1), "back_day": p.back_day or None,
                      "note": next((x for x in p.reasons if x.startswith(("out until", "expected back"))), r["status"].replace("_", " ").lower()),
                      "on_waivers": r["entry"] == "WAIVERS", "projection_only": not r["season_mpg"]})
    stash.sort(key=lambda x: -x["ppg"])
    out["stash"] = {"players": stash[:6], "ir_spots_free": max(0, ir_slots - len(on_ir)),
                    "ir_returning": [{"name": players[pid].name, "back_day": players[pid].back_day or None, "ppg": round(players[pid].ppg, 1)}
                                     for pid in on_ir if pid in players]}

    # The undroppable list against the wire.
    hygiene = []
    for name in plan.get("undroppable_not_found", []):
        hygiene.append(f"{name} is on your undroppable list but not on your roster: take him off")
    mine_ids = s["rosters"][me]
    for name in lg.undroppable:
        hit = match(name, [players[pid] for pid in mine_ids], lambda p: p.name)
        if hit and hit[0].ppg < replacement:
            hygiene.append(f"{hit[0].name} ({hit[0].ppg:.1f} a game) is below the wire ({replacement:.1f}) but on your undroppable list: "
                           "take him off, so the plan can drop him instead of a stream spot")
    out["hygiene"] = hygiene

    # The playoff rounds: which NBA teams play the most, and how many games your players get.
    rounds = []
    for i, m in enumerate(s["po_periods"]):
        days = set(s["days_of"][m])
        count = {t: len(g & days) for t, g in games.items() if t}
        best = sorted(count, key=lambda t: -count[t])
        top = count[best[0]] if best else 0
        rounds.append({"round": i + 1, "weeks": s["periods"][m], "days": [min(days), max(days)],
                       "most_games": [f"{_abbr(t)} {count[t]}" for t in best if count[t] >= top - 1][:10],
                       "fewest_games": [f"{_abbr(t)} {count[t]}" for t in best[::-1] if count[t] <= count[best[-1]] + 0][:5],
                       "yours": sorted(({"name": players[pid].name, "team": _abbr(players[pid].team), "games": count.get(players[pid].team, 0)}
                                        for pid in mine_ids), key=lambda x: x["games"])})
    out["playoff_schedule"] = rounds
    return out


def _pct(x: float) -> str:
    return f"{x:.0%}" if x >= 0.095 or x == 0 else f"{x:.1%}"


def format_briefing(b: dict) -> str:
    lines = [format_plan(b["streaming"]), ""]
    if b.get("odds"):
        me = next(o for o in b["odds"] if o["you"])
        lines.append(f"The title race (simulated): you make the playoffs {_pct(me['playoffs'])}, get a bye {_pct(me['bye'])}, win the league {_pct(me['title'])} "
                     f"(seed {me['seed']:.1f} on average)")
        lines.append("  Favourites: " + ", ".join(f"{o['team']} {_pct(o['title'])}" for o in b["odds"][:4] if not o["you"]))
    if b.get("trades"):
        lines.append("Trade ideas, best first: what each adds to your title odds over just letting the same players go for the wire "
                     "(the other team comes out no worse by its own measure):")
        for t in b["trades"]:
            gives = ", ".join(f"{n} ({p:g})" for n, p in zip(t["give"], t["give_ppg"]))
            note = f", {t['get_note']}" if t["get_note"] else ""
            fill = f"; refill from the wire: {', '.join(t['fill_from_wire'])}" if t["fill_from_wire"] else ""
            pg = t["playoff_games"]
            if pg["his"]:
                fill += f"; playoff games a round: his {'/'.join(map(str, pg['his']))}, yours {'/'.join(f'{x:g}' for x in pg['yours_average'])} on average"
            them = t["their_title"]
            lines.append(f"  {t['partner']}: get {t['get']} ({t['get_ppg']:g} a game{note}) for {gives}{fill}. "
                         f"Adds {t['trade_value']:+.1%}: title {_pct(t['title'])}, bye {_pct(t['bye'])}; their title odds {_pct(them[0])} -> {_pct(them[1])}"
                         + (f". Dropping them for the wire alone gets you {_pct(t['wire_instead'])}" if t["wire_instead"] > t["title"] - t["trade_value"] + 0.005 else ""))
    elif b.get("trades") == []:
        lines.append("No trade raises your title odds by enough right now.")
    if b.get("inactive_managers"):
        lines.append("  Not asked about trades (no moves all season, likely inactive): " + ", ".join(b["inactive_managers"]))
    st = b.get("stash") or {}
    if st.get("players"):
        free = st["ir_spots_free"]
        how = f"you have {free} free IR spot{'s' if free != 1 else ''}: stash the best one now" if free else "no IR spot free: add him the day he's back, or once an IR spot opens"
        lines.append(f"Worth stashing (core once healthy; {how}):")
        for p in st["players"]:
            flags = [p["note"]] + (["on waivers"] if p["on_waivers"] else []) + (["hasn't played this season: ESPN's projection only"] if p["projection_only"] else [])
            lines.append(f"  {p['name']} ({p['ppg']:g} a game): " + "; ".join(flags))
    for h in b.get("hygiene", []):
        lines.append(f"Roster: {h}")
    if b.get("playoff_schedule"):
        lines.append("Playoff rounds (load up on these teams' players when you set up each round):")
        for r in b["playoff_schedule"]:
            weak = [f"{x['name']} {x['games']}" for x in r["yours"][:3]]
            lines.append(f"  Round {r['round']}{' (skip it with a bye)' if r['round'] == 1 and len(b['playoff_schedule']) > 1 else ''} (weeks {'-'.join(str(w) for w in r['weeks'])}): most games {', '.join(r['most_games'])}; fewest {', '.join(r['fewest_games'])}. "
                         f"Your fewest: {', '.join(weak)}")
    lines.append(f"(Teams score {b['calibration']:.0%} of their healthy best lineups so far; your streaming has been worth {b['per_acquisition']:.0f} points an "
                 "acquisition, and you're assumed to use all of yours from here. Odds don't foresee new injuries.)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Today's streaming moves, your title odds and the trades that move them (ESPN basketball)")
    p.add_argument("--league", help="league name (or a unique part of it)")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--json", action="store_true", help="print the raw data")
    p.add_argument("--no-trades", action="store_true", help="skip the trade search")
    p.add_argument("--sims", type=int, default=4000, help="seasons simulated (default 4000)")
    args = p.parse_args(argv)
    b = briefing(load_config(args.config), args.league, trades=not args.no_trades, sims=args.sims)
    print(json.dumps(b, indent=2) if args.json else format_briefing(b))


if __name__ == "__main__":
    main()
