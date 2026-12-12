"""When the football preview is written and posted: timed to the week's first kickoff, not to a fixed weekday."""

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
WAIT_MAX = timedelta(hours=5, minutes=30)
SETUP_TIME = timedelta(minutes=2)
WRITE_UNTIL = timedelta(hours=12)
FALLBACK = time(17, 0)
LAST_WEEK = 18


@dataclass
class Plan:
    season: int
    week: int
    kickoff: datetime
    known: bool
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
            hh, mm = (int(x) for x in (g.get("gametime") or "13:00").split(":")[:2])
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
    post = bool(pending) and p.post_at - WAIT_MAX <= now < p.kickoff
    parts = [when, f"write from {p.write_at:%a %H:%M}, post at {p.post_at:%a %H:%M} UTC"]
    if write:
        parts.append(f"writing for {', '.join(missing)}")
    elif missing and now < p.write_at:
        parts.append(f"too early to write ({', '.join(missing)})")
    elif missing:
        parts.append(f"gave up writing ({', '.join(missing)}): the games are well under way")
    if post:
        parts.append(f"posting for {', '.join(pending)}" + (" (waiting for the time first)" if now < p.post_at - SETUP_TIME else ""))
    elif pending and now >= p.kickoff:
        parts.append(f"missed ({', '.join(pending)}): the first game has kicked off, so the preview isn't posted")
    elif pending:
        parts.append("not time to post yet")
    if not missing and not written:
        parts.append("every preview is already posted")
    return Decision(write, post, "; ".join(parts))


def league_states(cfg, store, season: int, week: int) -> dict[str, str]:
    """Each football league that posts previews: has this week's preview been written, posted, or neither?"""
    from .history import SEASON_REPORTS, label_for

    out = {}
    for lg in cfg.leagues:
        if lg.sport != "nfl" or "preview" not in lg.reports:
            continue
        if store.load(lg.name, season, SEASON_REPORTS["wrapped"]):
            continue
        record = store.load(lg.name, season, label_for("preview", week)) or {}
        out[lg.name] = "posted" if record.get("posted_at") else "written" if record.get("message") else "missing"
    return out


def check(cfg, store, now: datetime | None = None, games: list[dict] | None = None) -> tuple[Plan | None, Decision]:
    now = now or datetime.now(timezone.utc)
    season = nfl_season(now)
    week = game_week(season, now)
    if week is None:
        return None, Decision(False, False, f"the {season} NFL season isn't on")
    if games is None:
        try:
            from .model.data import games as nflverse_games
            from .net import DiskCache
            games = nflverse_games(DiskCache())
        except Exception as e:
            print(f"[kickoff] schedule unavailable: {type(e).__name__}: {e}")
            games = []
    p = plan(season, week, games)
    return p, decide(p, now, league_states(cfg, store, season, week))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="fantasybot.kickoff", description="Is it time to write or post this week's football preview?")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--history-dir", help="where reports are saved (default: history, or history.dir in config)")
    args = ap.parse_args(argv)

    from .config import load_config
    from .history import HistoryStore

    cfg = load_config(args.config)
    p, d = check(cfg, HistoryStore(args.history_dir or cfg.history_dir))
    print(d.reason)
    out = {"write": str(d.write).lower(), "post": str(d.post).lower(),
           "week": str(p.week) if p else "", "post_at": str(int((p.post_at - SETUP_TIME).timestamp())) if p else "0",
           "kickoff": str(int(p.kickoff.timestamp())) if p else "0"}
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.writelines(f"{k}={v}\n" for k, v in out.items())
    else:
        print(out)


if __name__ == "__main__":
    main()
