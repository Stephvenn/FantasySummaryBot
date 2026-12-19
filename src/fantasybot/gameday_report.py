"""The facts for a playoff game-day post: where each bracket game stands before a day's first kickoff."""

from __future__ import annotations

from datetime import date, datetime, timezone

from . import postseason
from .analysis import bracket
from .analysis import gameday as gd
from .analysis.odds import pct_value
from .analysis.weekly import scores_by_team
from .config import LeagueConfig
from .models import LeagueInfo, Side
from .providers.base import Provider
from .report_common import league_facts


def nfl_games(provider: Provider) -> list[dict]:
    from .model.data import games

    return games(provider.cache)


def upcoming_day(kicks: dict[str, datetime], now: datetime | None = None) -> date | None:
    """The next game day whose first kickoff is still ahead."""
    now = now or datetime.now(timezone.utc)
    return next((d for d in gd.game_days(kicks) if gd.day_start(kicks, d) > now), None)


def skip_reason(info: LeagueInfo, week: int, day: date | None, kicks: dict[str, datetime]) -> str | None:
    """Why there is no game-day post for this week and day, or None if there is one."""
    if info.sport != "nfl":
        return "game-day posts are for football leagues"
    if week <= info.reg_season_weeks:
        return f"week {week} is in the regular season; game-day posts are for the playoffs"
    if week > info.last_week:
        return "the season is over"
    days = gd.game_days(kicks)
    if day is None or day not in days:
        return f"no NFL games on {day} in week {week}" if day else f"no game day left in week {week}"
    if day == days[0]:
        return "the week's first game day has the preview"
    return None


def _side_facts(side: Side, now: gd.Standing, before: gd.Standing | None, kicks, day: date, names, seed: str,
                starter_slots: int | None, prev_start: datetime | None, cutoff: datetime) -> dict:
    out = {
        "team": names[side.team_id],
        "seed": seed,
        "points_so_far": round(now.banked, 1),
        "starters_left": len(now.left),
        "projected_final": round(now.projected_final, 1),
        "players_left": [{"player": p.name, "position": p.position, "plays": gd.when(kicks[gd.team_code(p.pro_team)]),
                          "projected": round(gd.expected(p), 1), **({"status": h} if (h := gd.health(p)) else {})}
                         for p in sorted(now.left, key=lambda p: kicks[gd.team_code(p.pro_team)])],
        "playing_today": [p.name for p in now.left if kicks[gd.team_code(p.pro_team)].astimezone(gd.EASTERN).date() == day],
    }
    if (alarms := gd.alarms(side, now, starter_slots)):
        out["lineup_alarms"] = alarms
    if before is not None and prev_start is not None:
        out["points_since_last_post"] = round(now.banked - before.banked, 1)
        if (moved := gd.movers(side, kicks, prev_start, cutoff)):
            out["biggest_swings_since_last_post"] = moved
    return out


def gameday_facts(provider: Provider, league: LeagueConfig | None, week: int, day: date, games: list[dict] | None = None) -> dict:
    info = provider.info()
    games = nfl_games(provider) if games is None else games
    kicks = gd.kickoffs(games, info.season, week)
    if (why := skip_reason(info, week, day, kicks)):
        raise LookupError(why)
    days = gd.game_days(kicks)
    cutoff = gd.day_start(kicks, day)
    prev_day = days[days.index(day) - 1]
    prev_start = gd.day_start(kicks, prev_day)
    schedule = provider.schedule()
    raw_teams = provider.teams()
    names = {t.id: t.name for t in raw_teams}
    k = gd.spread_factor(scores_by_team(schedule, info.reg_season_weeks))
    sides = provider.lineups(week)
    final = postseason.final_standings(info, raw_teams, schedule)
    opp = gd.opponents(games, info.season, week)

    facts: dict = {
        "report": "gameday",
        "league": league_facts(info, week=week, scoring=info.scoring, is_playoffs=True),
        "day": {"date": day.isoformat(), "name": f"{day:%A}", "first_kickoff": gd.when(cutoff),
                "previous_game_day": f"{prev_day:%A}", "game_day_of_week": f"{days.index(day) + 1} of {len(days)}",
                "is_last_game_day": day == days[-1]},
        "standings": [{"rank": i, "team": t.name, "team_id": str(t.id), "record": t.record, "points_for": round(t.points_for, 2)}
                      for i, t in enumerate(final, 1)],
        "standings_note": "Final regular-season standings, which set the seeds.",
        "nfl_games_today": sorted({f"{a} vs {b} ({gd.when(kicks[a])})" for a, b in opp.items() if a < b and kicks[a].astimezone(gd.EASTERN).date() == day}),
    }
    pairs, matchups = [], []
    chances: dict[tuple[str, str], float] = {}
    banked = {tid: gd.stand(side, kicks, cutoff, k).banked for tid, side in sides.items()}
    brackets_now = postseason.brackets(provider, info, raw_teams, schedule, bool(league and league.losers_bracket), week, (week, banked))
    for br in brackets_now:
        prefix = bracket.LABELS[br.kind]["prefix"]
        for g in br.games_in(week):
            a, b = g.teams
            if not (a and b) or a.team not in sides or b.team not in sides:
                continue
            sa, sb = sides[a.team], sides[b.team]
            na, nb = (gd.stand(s, kicks, cutoff, k) for s in (sa, sb))
            ba, bb = (gd.stand(s, kicks, prev_start, k) for s in (sa, sb))

            def settled(x: gd.Standing, y: gd.Standing) -> float | None:
                # On a tie the bracket sends the lower seed number on: the better seed in the playoffs, the worse one
                # (toward last place, so it loses) in the Toilet Bowl.
                if not gd.decided(x, y):
                    return None
                if x.banked != y.banked:
                    return float(x.banked > y.banked)
                return float((a.seed < b.seed) == (br.kind == "winners"))

            p = settled(na, nb)
            p = gd.chance(na, nb) if p is None else p
            p_before = settled(ba, bb)
            p_before = gd.chance(ba, bb) if p_before is None else p_before
            chances[a.team, b.team] = p
            pairs.append((sa, sb, p))
            row = {
                "bracket": "playoffs" if br.kind == "winners" else "toilet bowl",
                "round": g.round,
                "teams": [_side_facts(sa, na, ba, kicks, day, names, f"{prefix}{a.seed}", info.starter_slots, prev_start, cutoff),
                          _side_facts(sb, nb, bb, kicks, day, names, f"{prefix}{b.seed}", info.starter_slots, prev_start, cutoff)],
                "chance_to_win_pct": {names[a.team]: pct_value(100 * p), names[b.team]: pct_value(100 - 100 * p)},
                "chance_to_win_pct_before_last_game_day": {names[a.team]: pct_value(100 * p_before), names[b.team]: pct_value(100 - 100 * p_before)},
            }
            if gd.decided(na, nb):
                win, lose = (a, b) if p == 1.0 else (b, a)
                row["decided"] = {"winner": names[win.team], "loser": names[lose.team]}
            else:
                lead, trail = (na, nb) if na.banked >= nb.banked else (nb, na)
                behind = round(round(lead.banked, 1) - round(trail.banked, 1), 1)  # from the scores the post shows
                row["needs"] = {"trailing": names[trail.team], "behind_by": behind,
                                "leader_projected_left": round(lead.expected_left, 1), "trailing_projected_left": round(trail.expected_left, 1),
                                "trailing_needs_from_players_left": round(behind + round(lead.expected_left, 1), 1)}
            matchups.append(row)
    facts["matchups"] = matchups
    if (watch := gd.watch_game(pairs, kicks, opp, day, names)):
        facts["game_to_watch"] = watch

    def now_chance(g: bracket.Game) -> float | None:
        a, b = g.teams
        return chances.get((a.team, b.team)) if g.week == week else None

    facts.update(postseason.sections(brackets_now, names, {t.id: t.record for t in final}, postseason.spread(info, schedule), now_chance))
    return facts
