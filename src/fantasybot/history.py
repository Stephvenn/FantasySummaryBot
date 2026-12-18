"""Saved reports: what was collected, what was written, and whether it was posted."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable

from .analysis.insights import records_watch, season_efficiency
from .analysis.variety import plan_week
from .config import PRIVATE_REPORTS
from .net import write_json_atomic

REPORT_ORDER = {"draft": 0, "preview": 1, "gameday": 2, "recap": 3}
MAX_TREND_WEEKS = 10
MAX_POST_CHARS = 4000


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "league"


SEASON_REPORTS = {"draft": "draft", "wrapped": "season-wrapped"}


def label_for(report: str, week: int | None, day: date | None = None) -> str:
    if report in SEASON_REPORTS:
        return SEASON_REPORTS[report]
    return f"week{week:02d}-{report}" + (f"-{day:%a}".lower() if day else "")


def sort_key(report: str, week: int | None, day: str | None = None) -> tuple[int, int, str]:
    """Chronological order: draft, then week 1 preview, its game-day posts, week 1 recap, week 2 preview..."""
    return (0 if report == "draft" else 999 if report == "wrapped" else week or 0, REPORT_ORDER.get(report, 1), day or "")


def facts_hash(facts: dict) -> str:
    return hashlib.sha256(json.dumps(facts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def merge_records(upstream: dict, mine: dict) -> dict:
    """This run's record, keeping each field only the other run filled in (posted_at, pickem, sent_chunks)."""
    return mine | {k: v for k, v in upstream.items() if mine.get(k) is None}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class HistoryStore:
    def __init__(self, root: str | Path = "history"):
        self.root = Path(root)

    def bind(self, lg, earlier_ids: Callable[[], list[str]] = list) -> None:
        """Tie this league's history folder to the league itself (platform, sport and id), or to its renewal by the platform."""
        folder = self.root / slug(lg.name)
        marker = folder / "league.json"
        identity = {"platform": lg.platform, "sport": lg.sport, "league_id": str(lg.league_id)}
        try:
            saved = json.loads(marker.read_text())
        except (OSError, ValueError):
            saved = None
        renewed = saved is not None and saved != identity and {k: saved.get(k) for k in ("platform", "sport")} == \
            {k: identity[k] for k in ("platform", "sport")} and str(saved.get("league_id")) in earlier_ids()
        if saved is None or renewed:
            write_json_atomic(marker, identity, indent=1)
        elif saved != identity:
            raise RuntimeError(f"The saved history for {lg.name!r} belongs to a different league ({saved['platform']} {saved['league_id']}). "
                               "Use a new league name, or delete that history folder on purpose.")

    def _dir(self, league: str, season: int) -> Path:
        return self.root / slug(league) / str(season)

    def path(self, league: str, season: int, label: str) -> Path:
        return self._dir(league, season) / f"{label}.json"

    def load(self, league: str, season: int, label: str) -> dict | None:
        try:
            return json.loads(self.path(league, season, label).read_text())
        except (OSError, ValueError):
            return None

    def save(self, record: dict) -> Path:
        p = self.path(record["league"], record["season"], record["label"])
        write_json_atomic(p, record, indent=1, ensure_ascii=False)
        return p

    def seasons(self, league: str) -> list[int]:
        """Seasons with saved records, newest first."""
        folder = self.root / slug(league)
        return sorted((int(p.name) for p in folder.glob("*") if p.name.isdigit()), reverse=True) if folder.is_dir() else []

    def records(self, league: str, season: int) -> list[dict]:
        out = []
        for p in sorted(self._dir(league, season).glob("*.json")):
            try:
                out.append(json.loads(p.read_text()))
            except ValueError:
                continue
        out.sort(key=lambda r: sort_key(r["report"], r.get("week"), r.get("day")))
        return out

    def context(self, league: str, season: int, report: str, week: int | None, previous_posts: int = 2, facts: dict | None = None,
                day: date | None = None, reactions: dict | None = None) -> dict:
        """History the AI sees: trends from earlier weeks plus the most recent posts."""
        here = sort_key(report, week, day.isoformat() if day else None)
        before = [r for r in self.records(league, season) if sort_key(r["report"], r.get("week"), r.get("day")) < here and r["report"] not in PRIVATE_REPORTS]
        ctx: dict = {}
        if not before:
            return self._with_variety(ctx, report, week, facts, before, league, season, reactions)

        trends: dict[str, dict] = {}
        recaps = [r for r in before if r["report"] == "recap"][-MAX_TREND_WEEKS:]
        for r in recaps:
            f, w = r.get("facts") or {}, r.get("week")
            for s in f.get("standings", []):
                t = trends.setdefault(s["team"], {"week": [], "record": [], "standing": [], "power_rank": [], "playoff_pct": []})
                t["week"].append(w)
                t["record"].append(s["record"])
                t["standing"].append(s["rank"])
                t["power_rank"].append(s.get("power_rank"))
                t["playoff_pct"].append(s.get("playoff_pct"))
        if trends:
            ctx["trends_by_team"] = trends
            ctx["trends_note"] = "Values by week from earlier recaps (oldest first). Compare with this week's numbers to describe movement."

        weekly_awards = [
            {"week": r.get("week"), "high_score": a.get("high_score"), "low_score": a.get("low_score"), "player_of_the_week": a.get("player_of_the_week")}
            for r in recaps
            if (a := (r.get("facts") or {}).get("awards"))
        ]
        if weekly_awards:
            ctx["past_awards"] = weekly_awards

        outlooks = [r for r in before if r["report"] == "dynasty"]
        if report == "dynasty" and outlooks:
            last = outlooks[-1]
            ctx["last_outlook"] = {
                "label": last["label"],
                "teams": {
                    o["team"]: {k: o.get(k) for k in ("future_rank", "win_now_rank", "future_score", "window")}
                    for o in (last.get("facts") or {}).get("outlook", [])
                },
            }

        if report == "recap" and facts:
            if facts.get("lineup_efficiency_this_week"):
                earlier = [(r.get("facts") or {}).get("lineup_efficiency_this_week") for r in before if r["report"] == "recap"]
                ctx["season_lineup_efficiency"] = season_efficiency([e for e in earlier if e], facts["lineup_efficiency_this_week"])
            if facts.get("awards"):
                past = [dict(r, season=season) for r in before if r["report"] == "recap"]
                for old in self.seasons(league):
                    if old != season:
                        past += [dict(r, season=old) for r in self.records(league, old) if r["report"] == "recap"]
                ctx["records_watch"] = records_watch(past, facts["awards"])

        if notes := [r for r in before if r.get("notebook") and r.get("posted_at")]:
            ctx["notebook"] = {"from": notes[-1]["label"], "text": notes[-1]["notebook"]}

        written = [r for r in before if r.get("message") and r.get("posted_at") and r.get("writer") != "template"][-previous_posts:] if previous_posts else []
        if written:
            ctx["previous_posts"] = [{"report": r["label"], "text": r["message"][:MAX_POST_CHARS]} for r in written]
        return self._with_variety(ctx, report, week, facts, before, league, season, reactions)

    @staticmethod
    def _with_variety(ctx: dict, report: str, week: int | None, facts: dict | None, before: list[dict], league: str, season: int,
                       reactions: dict | None = None) -> dict:
        """Add the variety plan (this league's own earlier posts only: `before` came from its own folder)."""
        if plan := plan_week(report, week, facts or {}, before, league, season, ctx, reactions):
            ctx["variety"] = plan
        return ctx


if __name__ == "__main__":
    if sys.argv[1:2] != ["merge"] or len(sys.argv) != 4:
        sys.exit("usage: python -m fantasybot.history merge UPSTREAM_FILE MINE_FILE")
    merged = merge_records(*(json.loads(Path(f).read_text()) for f in sys.argv[2:]))
    print(json.dumps(merged, indent=1, ensure_ascii=False))
