"""When the football recap, preview and playoff game-day posts are written and posted, from the saved posts and the NFL calendar."""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from .analysis.gameday import EASTERN, kickoffs
from .weeks import nfl_games_end, nfl_games_over, nfl_kickoff, nfl_season, nfl_week_end_ms

POST_LEAD = timedelta(hours=1)
PREVIEW_LEAD = timedelta(hours=2)
WRITE_LEAD = timedelta(hours=2)  # at least one hourly check lands in the hour before posting
ALERT_WINDOW = timedelta(hours=1)
WAIT_MAX = timedelta(hours=5, minutes=30)
SETUP_TIME = timedelta(minutes=2)
FALLBACK = time(16, 0)  # Wednesday, UTC: before any first kickoff the NFL schedules (Wednesday openers, Christmas)
FALLBACK_WEEKS = 18
GAME_LENGTH = timedelta(hours=4)
DAY_WRITE_LEAD = timedelta(hours=12)
RECAP_POST = time(16, 0)
MORNING_POST = time(10, 0)


@dataclass
class Plan:
    season: int
    week: int
    kickoff: datetime
    known: bool
    week_start: datetime

    @property
    def post_at(self) -> datetime:
        return self.kickoff - PREVIEW_LEAD

    @property
    def write_at(self) -> datetime:
        return max(self.post_at - WRITE_LEAD, self.week_start)

    @property
    def write_until(self) -> datetime:
        return self.kickoff  # a preview written after its games start can never be posted

    @property
    def deadline(self) -> datetime:
        return self.kickoff


def post_time(kickoff: datetime) -> datetime:
    """10am Eastern on the day of `kickoff`, or an hour before it when it starts earlier than 11am."""
    morning = datetime.combine(kickoff.astimezone(EASTERN).date(), MORNING_POST, EASTERN).astimezone(timezone.utc)
    return min(morning, kickoff - POST_LEAD)


def _utc(ms: float) -> datetime:
    return datetime.fromtimestamp(ms / 1000, timezone.utc)


def nfl_weeks(games: list[dict] | None, season: int) -> int:
    """The NFL regular season's length from nflverse schedule rows, or FALLBACK_WEEKS when they have none for `season`."""
    weeks = [int(g["week"]) for g in games or [] if str(g.get("season")) == str(season) and g.get("game_type") == "REG" and str(g.get("week", "")).isdigit()]
    return max(weeks, default=FALLBACK_WEEKS)


def game_week(season: int, now: datetime, last_week: int) -> int | None:
    """The NFL week being played or about to be (weeks run Tuesday to Tuesday); None before or after the season."""
    if now < nfl_kickoff(season) - timedelta(days=9):
        return None
    for week in range(1, last_week + 1):
        if now.timestamp() * 1000 < nfl_week_end_ms(season, week):
            return week
    return None


def first_kickoff(season: int, week: int, games: list[dict] | None) -> tuple[datetime, bool]:
    """The first regular-season kickoff of `week` (UTC) from nflverse rows, and whether it was found."""
    starts = kickoffs(games or [], season, week).values()
    if starts:
        return min(starts), True
    wednesday = (nfl_kickoff(season) + timedelta(days=7 * (week - 1) - 1)).date()
    return datetime.combine(wednesday, FALLBACK, timezone.utc), False


def plan(season: int, week: int, games: list[dict] | None) -> Plan:
    kickoff, known = first_kickoff(season, week, games)
    return Plan(season, week, kickoff, known, _utc(nfl_week_end_ms(season, week - 1)) if week > 1 else kickoff - timedelta(days=7))


@dataclass
class DayPlan:
    """A playoff game-day post: written within DAY_WRITE_LEAD of posting but never before the previous game day's games are over."""
    season: int
    week: int
    day: date
    kickoff: datetime
    write_at: datetime

    @property
    def post_at(self) -> datetime:
        return post_time(self.kickoff)

    @property
    def write_until(self) -> datetime:
        return self.kickoff

    @property
    def deadline(self) -> datetime:
        return self.kickoff


def day_plans(season: int, week: int, games: list[dict] | None) -> list[DayPlan]:
    """Every game day of `week` after its first (the first has the preview)."""
    by_day: dict[date, list[datetime]] = {}
    for kick in kickoffs(games or [], season, week).values():
        by_day.setdefault(kick.astimezone(EASTERN).date(), []).append(kick)
    days = sorted(by_day)
    return [DayPlan(season, week, d, min(by_day[d]), max(max(by_day[prev]) + GAME_LENGTH, post_time(min(by_day[d])) - DAY_WRITE_LEAD))
            for prev, d in zip(days, days[1:])]


@dataclass
class Decision:
    write: bool
    post: bool
    reason: str
    report: str = "preview"
    day: date | None = None
    alert: str = ""  # for the owner's private channel: set only in the hour after a post is missed


@dataclass
class RecapPlan:
    """Last week's recap: written once its games are over, posted Tuesday 16:00 UTC (11am EST), stale once the next week kicks off."""
    season: int
    week: int
    write_at: datetime
    post_at: datetime
    deadline: datetime

    @property
    def write_until(self) -> datetime:
        return self.deadline


def finished_week(season: int, now: datetime, last_week: int) -> int | None:
    """The latest NFL week whose games are all over, or None before the first one ends."""
    week = game_week(season, now, last_week)
    if week is None:
        return None
    week = week if nfl_games_over(season, week, now) else week - 1
    return week or None


def recap_plan(season: int, week: int, games: list[dict] | None) -> RecapPlan:
    over = nfl_games_end(season, week)
    return RecapPlan(season, week, over, datetime.combine(over.date(), RECAP_POST, timezone.utc), first_kickoff(season, week + 1, games)[0])


def _decide_window(p: Plan | DayPlan | RecapPlan, now: datetime, states: dict[str, str], when: str, report: str, day: date | None = None) -> Decision:
    """Write from `p.write_at` until `p.write_until`, post at `p.post_at`, and never post once `p.deadline` has passed."""
    if not states:
        return Decision(False, False, f"{when}; no league wants one", report, day)
    missing = [lg for lg, s in states.items() if s == "missing"]
    written = [lg for lg, s in states.items() if s == "written"]
    write = bool(missing) and p.write_at <= now < p.write_until
    pending = written + (missing if write else [])
    post = bool(pending) and p.post_at - WAIT_MAX <= now < p.deadline
    parts = [when, f"write from {p.write_at:%a %H:%M}, post at {p.post_at:%a %H:%M} UTC"]
    if write:
        parts.append(f"writing for {', '.join(missing)}")
    elif missing and now < p.write_at:
        parts.append(f"too early to write ({', '.join(missing)})")
    elif missing:
        parts.append(f"gave up writing ({', '.join(missing)}): too late")
    if post:
        parts.append(f"posting for {', '.join(pending)}" + (" (waiting for the time first)" if now < p.post_at - SETUP_TIME else ""))
    elif pending and now >= p.deadline:
        parts.append(f"missed ({', '.join(pending)}): the games it comes before have kicked off")
    elif pending:
        parts.append("not time to post yet")
    if not missing and not written:
        parts.append("all already posted")
    alert = ""
    if missing and p.write_until <= now < p.write_until + ALERT_WINDOW:
        alert = f"{report} never got written for {', '.join(missing)}"
    elif pending and p.deadline <= now < p.deadline + ALERT_WINDOW:
        alert = f"{report} was written but never posted for {', '.join(pending)}"
    return Decision(write, post, "; ".join(parts), report, day, alert)


def decide_day(p: DayPlan, now: datetime, states: dict[str, str]) -> Decision:
    """`states` maps each league that wants this game-day post to 'missing', 'written' or 'posted'."""
    return _decide_window(p, now, states, f"week {p.week} game day {p.day:%a %b %d}: first kickoff {p.kickoff:%H:%M} UTC", "gameday", p.day)


def decide_recap(p: RecapPlan, now: datetime, states: dict[str, str]) -> Decision:
    """`states` maps each league that wants this recap to 'missing', 'written' or 'posted'."""
    return _decide_window(p, now, states, f"week {p.week} recap: next kickoff {p.deadline:%a %b %d %H:%M} UTC", "recap")


def decide(p: Plan, now: datetime, states: dict[str, str]) -> Decision:
    """`states` maps each league that wants a preview this week to 'missing', 'written' or 'posted'."""
    return _decide_window(p, now, states, f"week {p.week}: first kickoff {p.kickoff:%a %b %d %H:%M} UTC{'' if p.known else ' (schedule unavailable: assuming an early Wednesday kickoff)'}", "preview")


def _state(record: dict | None) -> str:
    record = record or {}
    return "posted" if record.get("posted_at") else "written" if record.get("message") and not record.get("dry_run") else "missing"


def regular_season_weeks(store, league: str, season: int) -> int | None:
    """The league's regular-season length, from its most recent saved post."""
    for r in reversed(store.records(league, season)):
        weeks = ((r.get("facts") or {}).get("league") or {}).get("regular_season_weeks")
        if weeks:
            return int(weeks)
    return None


def report_states(cfg, store, report: str, season: int, week: int, day: date | None = None) -> dict[str, str]:
    """Each football league that posts `report` (game days only in its playoffs): written, posted or neither; after Wrapped, only a saved recap counts."""
    from .history import SEASON_REPORTS, label_for

    out = {}
    for lg in cfg.leagues:
        if lg.sport != "nfl" or report not in lg.reports:
            continue
        record = store.load(lg.name, season, label_for(report, week, day))
        if (report != "recap" or not record) and store.load(lg.name, season, SEASON_REPORTS["wrapped"]):
            continue
        if report == "gameday" and ((reg := regular_season_weeks(store, lg.name, season)) is None or week <= reg):
            continue
        out[lg.name] = _state(record)
    return out


def check(cfg, store, now: datetime | None = None, games: list[dict] | None = None) -> tuple[Plan | DayPlan | RecapPlan | None, Decision]:
    """The one post to write or post now: the preview first, then a game day, then last week's recap (it has no hard deadline)."""
    now = now or datetime.now(timezone.utc)
    season = nfl_season(now)
    if games is None:
        try:
            from .model.data import games as nflverse_games
            from .net import DiskCache
            games = nflverse_games(DiskCache())
        except Exception as e:
            print(f"[kickoff] schedule unavailable: {type(e).__name__}: {e}")
            games = []
    last_week = nfl_weeks(games, season)
    week = game_week(season, now, last_week)
    if week is None:
        return None, Decision(False, False, f"the {season} NFL season isn't on")
    p = plan(season, week, games)
    d = decide(p, now, report_states(cfg, store, "preview", season, week))
    if d.write or d.post:
        return p, d
    reasons = [d.reason]
    upcoming = next((x for x in day_plans(season, week, games) if now < x.kickoff), None)
    if upcoming:
        dd = decide_day(upcoming, now, report_states(cfg, store, "gameday", season, week, upcoming.day))
        if dd.write or dd.post:
            return upcoming, dd
        reasons.append(dd.reason)
    done = finished_week(season, now, last_week)
    if done:
        rp = recap_plan(season, done, games)
        rd = decide_recap(rp, now, report_states(cfg, store, "recap", season, done))
        if rd.write or rd.post:
            return rp, rd
        reasons.append(rd.reason)
    return p, Decision(False, False, " | ".join(reasons))


def outlook_wednesday(started: datetime) -> date | None:
    """The month's first Wednesday that a Wednesday run started at `started` (maybe days late) was scheduled for, or None."""
    wednesday = started.date() - timedelta(days=(started.weekday() - 2) % 7)
    return wednesday if wednesday.day <= 7 else None


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="fantasybot.kickoff", description="Is it time to write or post last week's recap, this week's football preview or a playoff game-day post?")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--history-dir", help="where reports are saved (default: history, or history.dir in config)")
    ap.add_argument("--outlook-day", nargs="?", const="now", metavar="STARTED",
                    help="instead: print the first Wednesday a dynasty-outlook run started at STARTED (ISO time, default now) belongs to, or nothing")
    args = ap.parse_args(argv)
    if args.outlook_day:
        started = datetime.now(timezone.utc) if args.outlook_day == "now" else datetime.fromisoformat(args.outlook_day)
        print(day.isoformat() if (day := outlook_wednesday(started.astimezone(timezone.utc))) else "")
        return

    from .config import load_config
    from .history import HistoryStore

    cfg = load_config(args.config)
    p, d = check(cfg, HistoryStore(args.history_dir or cfg.history_dir))
    print(d.reason)
    out = {"write": str(d.write).lower(), "post": str(d.post).lower(), "report": d.report, "day": d.day.isoformat() if d.day else "",
           "week": str(p.week) if p else "", "post_at": str(int((p.post_at - SETUP_TIME).timestamp())) if p else "0",
           "kickoff": str(int(p.deadline.timestamp())) if p else "0", "alert": d.alert}
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.writelines(f"{k}={v}\n" for k, v in out.items())
    else:
        print(out)


if __name__ == "__main__":
    main()
