"""When the football preview is written and posted: timed to the week's first kickoff, not to a fixed weekday.

Most weeks open with Thursday Night Football, but some open earlier: a Wednesday game (2026 weeks 1 and 12) or
Thanksgiving afternoon. A preview on a fixed Thursday schedule then lands after a game has been played. Instead:

- posted POST_LEAD (1 hour) before the week's first kickoff;
- written WRITE_LEAD before that kickoff, but never before the week starts (the Tuesday after Monday night,
  so after the recap). The lead is long because GitHub often starts scheduled jobs hours late; it also leaves
  time for the review copy and for retries.

The preview workflow (.github/workflows/preview.yml) runs `python -m fantasybot.kickoff` often and only writes
or posts when it says so. Kickoff times come from the nflverse schedule; if that can't be read, the old timing
is used (posted Thursday 16:00 UTC). Only football leagues with `preview` in their reports are covered.

The same checks also catch up last week's recap. The write workflow's Tuesday cron runs are the usual path, but
GitHub sometimes drops scheduled runs altogether (on 2026-11-24 the 07:17 write; on 2026-12-01 the 07:17 write,
its 11:17 backup and the 16:00 post). So any check after the week is over (Tuesday 12:00 UTC) writes a recap
that is still missing, and from RECAP_POST (Tuesday 16:00 UTC, the post workflow's usual time) posts one that
is written but not posted, until the next week's first kickoff. Whichever run gets through first does it; the
written and posted marks in history keep it from happening twice.
"""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .weeks import nfl_kickoff, nfl_week_end_ms

EASTERN = ZoneInfo("America/New_York")  # nflverse kickoff times are US Eastern
POST_LEAD = timedelta(hours=1)
WRITE_LEAD = timedelta(hours=20)
WAIT_MAX = timedelta(minutes=65)  # a check this close to posting time waits for it (the checks run hourly)
SETUP_TIME = timedelta(minutes=2)  # the post job's checkout and install, so the post lands on time
WRITE_UNTIL = timedelta(hours=12)  # keep retrying a missing write until this long after the first kickoff
FALLBACK = time(17, 0)  # no schedule: kick off Thursday 17:00 UTC, so the post goes at the old 16:00 UTC
LAST_WEEK = 18
RECAP_POST = timedelta(hours=4)  # after the week ends at Tuesday 12:00 UTC: 16:00 UTC, as in post.yml


@dataclass
class Plan:
    season: int
    week: int
    kickoff: datetime  # the week's first game, UTC
    known: bool  # False when the schedule couldn't be read and the fallback time is used
    week_start: datetime
    week_end: datetime

    @property
    def post_at(self) -> datetime:
        return self.kickoff - POST_LEAD

    @property
    def write_at(self) -> datetime:
        return max(self.kickoff - WRITE_LEAD, self.week_start)


def _utc(ms: float) -> datetime:
    return datetime.fromtimestamp(ms / 1000, timezone.utc)


def nfl_season(now: datetime) -> int:
    return now.year if now.month >= 3 else now.year - 1


def game_week(season: int, now: datetime) -> int | None:
    """The NFL week being played or about to be (weeks run Tuesday to Tuesday); None before or after the season."""
    if now < nfl_kickoff(season) - timedelta(days=9):
        return None
    for week in range(1, LAST_WEEK + 1):
        if now.timestamp() * 1000 < nfl_week_end_ms(season, week):
            return week
    return None


def first_kickoff(season: int, week: int, games: list[dict] | None) -> tuple[datetime, bool]:
    """The first regular-season kickoff of `week` (UTC) from nflverse rows, and whether it was found."""
    starts = []
    for g in games or []:
        if str(g.get("season")) != str(season) or g.get("game_type") != "REG" or str(g.get("week")) != str(week) or not g.get("gameday"):
            continue
        try:
            day = date.fromisoformat(g["gameday"])
            hh, mm = (int(x) for x in (g.get("gametime") or "13:00").split(":")[:2])  # no time listed: assume the earliest usual slot
        except ValueError:
            continue
        starts.append(datetime.combine(day, time(hh, mm), EASTERN).astimezone(timezone.utc))
    if starts:
        return min(starts), True
    thursday = (nfl_kickoff(season) + timedelta(days=7 * (week - 1))).date()
    return datetime.combine(thursday, FALLBACK, timezone.utc), False


def plan(season: int, week: int, games: list[dict] | None) -> Plan:
    kickoff, known = first_kickoff(season, week, games)
    return Plan(season, week, kickoff, known, _utc(nfl_week_end_ms(season, week - 1)) if week > 1 else kickoff - timedelta(days=7),
                _utc(nfl_week_end_ms(season, week)))


@dataclass
class Decision:
    write: bool
    post: bool
    reason: str


def decide(p: Plan, now: datetime, states: dict[str, str]) -> Decision:
    """`states` maps each league that wants a preview this week to 'missing', 'written' or 'posted'."""
    missing = [lg for lg, s in states.items() if s == "missing"]
    written = [lg for lg, s in states.items() if s == "written"]
    when = f"week {p.week}: first kickoff {p.kickoff:%a %b %d %H:%M} UTC{'' if p.known else ' (schedule unavailable: the usual Thursday timing)'}"
    if not states:
        return Decision(False, False, f"{when}; no league wants a preview")
    write = bool(missing) and p.write_at <= now < p.kickoff + WRITE_UNTIL
    pending = written + (missing if write else [])
    post = bool(pending) and p.post_at - WAIT_MAX <= now < p.week_end
    parts = [when, f"write from {p.write_at:%a %H:%M}, post at {p.post_at:%a %H:%M} UTC"]
    if write:
        parts.append(f"writing for {', '.join(missing)}")
    elif missing and now < p.write_at:
        parts.append(f"too early to write ({', '.join(missing)})")
    elif missing:
        parts.append(f"gave up writing ({', '.join(missing)}): the games are well under way")
    if post:
        parts.append(f"posting for {', '.join(pending)}" + (" (waiting for the time first)" if now < p.post_at - SETUP_TIME else ""))
    elif pending:
        parts.append("not time to post yet")
    if not missing and not written:
        parts.append("every preview is already posted")
    return Decision(write, post, "; ".join(parts))


@dataclass
class RecapPlan:
    season: int
    week: int  # the week being recapped: the one that just finished
    write_at: datetime  # when that week is over
    post_at: datetime
    until: datetime  # the next week's first kickoff: past it, a late recap is no longer caught up


def recap_plan(p: Plan) -> RecapPlan | None:
    """The catch-up window for the recap of the week before `p`'s week; None in week 1 (nothing to recap)."""
    if p.week <= 1:
        return None
    return RecapPlan(p.season, p.week - 1, p.week_start, p.week_start + RECAP_POST, p.kickoff)


def decide_recap(r: RecapPlan, now: datetime, states: dict[str, str]) -> Decision:
    """`states` maps each league that wants last week's recap to 'missing', 'written' or 'posted'."""
    missing = [lg for lg, s in states.items() if s == "missing"]
    written = [lg for lg, s in states.items() if s == "written"]
    when = f"week {r.week} recap: write from {r.write_at:%a %H:%M}, post at {r.post_at:%a %H:%M} UTC, until {r.until:%a %H:%M} UTC"
    if not states:
        return Decision(False, False, f"{when}; no league wants a recap")
    write = bool(missing) and r.write_at <= now < r.until
    pending = written + (missing if write else [])
    post = bool(pending) and r.post_at - WAIT_MAX <= now < r.until
    parts = [when]
    if write:
        parts.append(f"catching up the write for {', '.join(missing)}")
    elif missing and now >= r.until:
        parts.append(f"gave up on ({', '.join(missing)}): the next week has kicked off")
    if post:
        parts.append(f"posting for {', '.join(pending)}" + (" (waiting for the time first)" if now < r.post_at - SETUP_TIME else ""))
    elif pending and now < r.until:
        parts.append("not time to post yet")
    if not missing and not written:
        parts.append("every recap is already posted")
    return Decision(write, post, "; ".join(parts))


def recap_states(cfg, store, season: int, week: int) -> dict[str, str]:
    """Each football league that posts recaps: has `week`'s recap been written, posted, or neither?"""
    return _states(cfg, store, season, week, "recap")


def league_states(cfg, store, season: int, week: int) -> dict[str, str]:
    """Each football league that posts previews: has this week's preview been written, posted, or neither?"""
    return _states(cfg, store, season, week, "preview")


def _states(cfg, store, season: int, week: int, report: str) -> dict[str, str]:
    from .history import SEASON_REPORTS, label_for

    out = {}
    for lg in cfg.leagues:
        if lg.sport != "nfl" or report not in lg.reports:
            continue
        if store.load(lg.name, season, SEASON_REPORTS["wrapped"]):  # the season is over for this league
            continue
        record = store.load(lg.name, season, label_for(report, week)) or {}
        out[lg.name] = "posted" if record.get("posted_at") else "written" if record.get("message") else "missing"
    return out


def check(cfg, store, now: datetime | None = None, games: list[dict] | None = None) -> tuple[Plan | None, Decision]:
    now = now or datetime.now(timezone.utc)
    season = nfl_season(now)
    week = game_week(season, now)
    if week is None:
        return None, Decision(False, False, f"the {season} NFL season isn't on")
    p = plan(season, week, load_games() if games is None else games)
    return p, decide(p, now, league_states(cfg, store, season, week))


def check_recap(cfg, store, p: Plan | None, now: datetime | None = None) -> tuple[RecapPlan | None, Decision]:
    """Should a missing or unposted recap of last week be caught up now? `p` is this week's plan from check()."""
    now = now or datetime.now(timezone.utc)
    r = recap_plan(p) if p else None
    if r is None:
        return None, Decision(False, False, "no finished week to recap")
    return r, decide_recap(r, now, recap_states(cfg, store, r.season, r.week))


def load_games() -> list[dict]:
    try:
        from .model.data import games as nflverse_games
        from .net import DiskCache
        return nflverse_games(DiskCache())
    except Exception as e:  # fall back on the usual Thursday timing rather than skip the preview
        print(f"[kickoff] schedule unavailable: {type(e).__name__}: {e}")
        return []


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="fantasybot.kickoff", description="Is it time to write or post this week's football preview?")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--history-dir", help="where reports are saved (default: history, or history.dir in config)")
    args = ap.parse_args(argv)

    from .config import load_config
    from .history import HistoryStore

    cfg = load_config(args.config)
    store = HistoryStore(args.history_dir or cfg.history_dir)
    p, d = check(cfg, store)
    r, rd = check_recap(cfg, store, p)
    print(d.reason)
    print(rd.reason)
    out = {"write": str(d.write).lower(), "post": str(d.post).lower(),
           "week": str(p.week) if p else "", "post_at": str(int((p.post_at - SETUP_TIME).timestamp())) if p else "0",
           "recap_write": str(rd.write).lower(), "recap_post": str(rd.post).lower(),
           "recap_week": str(r.week) if r else "", "recap_post_at": str(int((r.post_at - SETUP_TIME).timestamp())) if r else "0"}
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.writelines(f"{k}={v}\n" for k, v in out.items())
    else:
        print(out)


if __name__ == "__main__":
    main()
