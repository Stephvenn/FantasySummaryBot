"""A variety plan for each weekly post, so the recap and preview stop reading like the same template every week."""

from __future__ import annotations

import hashlib
import re

from .pickups import CLOSE_LOSS
from .reactions import matches

RECENT_FEATURES = 3
RECENT_OPENINGS = 6
RECENT_SPOTLIGHTS = 3


PHASES = {
    "opening": "The season is young. Draft and pickup verdicts, early surprises and what the first results do and don't prove.",
    "midseason": "Trends and what they mean: who is rising or fading, whether records match rosters, and luck.",
    "stretch_run": "The playoff race is the story: clinch and elimination math, must-win games, the bubble and who controls their own fate.",
    "playoffs": "Win or go home. Who advanced, who is out, and what each result does to the path to the title.",
    "championship": "The title game is the whole story. Everything else is a footnote.",
}


def season_phase(league: dict) -> str:
    """Opening, midseason, stretch_run, playoffs or championship, from the league's week and schedule."""
    week = league.get("week") or 0
    reg = league.get("regular_season_weeks") or 14
    if league.get("is_playoffs") or week > reg:
        rounds = max(1, ((league.get("playoff_teams") or 6) - 1).bit_length())
        return "championship" if week >= reg + rounds else "playoffs"
    left = league.get("weeks_left_in_regular_season")
    left = reg - week if left is None else left
    if left <= 4:
        return "stretch_run"
    return "opening" if week <= 3 else "midseason"


def _trend_movers(ctx: dict, facts: dict) -> list[str]:
    out = []
    now = {r["team"].strip(): r for r in facts.get("standings") or [] if r.get("team")}
    for team, t in (ctx.get("trends_by_team") or {}).items():
        peak = max((x for x in t.get("playoff_pct") or [] if x is not None), default=None)
        cur = (now.get(team.strip()) or {}).get("playoff_pct")
        if peak is not None and cur is not None and peak - cur >= 20:
            out.append(f"{team}: playoff odds were {peak:.0f}% at their best this season and are {cur:.0f}% now")
    return out


def _has_trends(ctx: dict, weeks: int = 3) -> bool:
    return any(len(t.get("week") or []) >= weeks for t in (ctx.get("trends_by_team") or {}).values())


def _rematches(facts: dict) -> list[str]:
    games = facts.get("next_week_matchups") or facts.get("matchups") or []
    return [f"{g['summary']}; earlier this season: " + "; ".join(f"week {m['week']}: {m['result']}" for m in g["earlier_meetings"]) for g in games if g.get("earlier_meetings")]


def _recap_numbers(facts, ctx):
    return [] if facts.get("awards") else None


def _recap_report_card(facts, ctx):
    eff = ctx.get("season_lineup_efficiency") or []
    return [] if facts.get("lineup_efficiency_this_week") and eff and max(r.get("weeks", 0) for r in eff) >= 3 else None


def _recap_stock(facts, ctx):
    return [] if _has_trends(ctx) else None


def _recap_hot_seat(facts, ctx):
    return _trend_movers(ctx, facts) or None


def _recap_overreaction(facts, ctx):
    return [] if len(facts.get("story_hooks") or []) >= 2 else None


def _any_rematch(facts, ctx):
    return _rematches(facts) or None


def _preview_lock(facts, ctx):
    return [] if facts.get("matchups") else None


def _preview_confidence(facts, ctx):
    return [] if len(facts.get("matchups") or []) >= 4 else None


def _preview_over_under(facts, ctx):
    games = facts.get("matchups") or []
    if not games or not all(g.get("home", {}).get("projected") and g.get("away", {}).get("projected") for g in games):
        return None
    return [f"{g['home']['team']} vs {g['away']['team']}: line {(g.get('odds') or {}).get('over_under') or round(g['home']['projected'] + g['away']['projected'], 1):g}"
            for g in games]


def _preview_spotlight(facts, ctx):
    return [] if facts.get("position_edges") else None


FEATURES = {
    "recap": [
        ("by_the_numbers", "🔢 By the Numbers", "Three to five one-line bullets, each built on a single number from this week's awards, scores or lineup efficiency. Let the numbers be the joke.", _recap_numbers),
        ("report_card", "📝 Manager Report Card", "Grade the managers on lineups: this week's best and worst `lineup_efficiency_this_week` next to the season-long `history.season_lineup_efficiency`. Hand out a few letter grades, each backed by a number.", _recap_report_card),
        ("stock", "📈 Stock Up, Stock Down", "Using `history.trends_by_team` and the standings, name the teams whose power rank or playoff odds moved most over the weeks, one up and one down, with the numbers.", _recap_stock),
        ("hot_seat", "🔥 Hot Seat", "A team whose playoff odds have fallen sharply (see the evidence). Say what changed, what they need now and how little room is left.", _recap_hot_seat),
        ("overreaction", "🌡️ Overreaction Corner", "Take two of the `story_hooks`, state each as the loudest possible hot take, then rule it an overreaction or legit using the numbers.", _recap_overreaction),
        ("rematch", "🔁 Rematch Watch", "A game next week that two teams have already played this season (see the evidence). Say what happened last time and what is different now, using only the data.", _any_rematch),
    ],
    "preview": [
        ("lock", "🔒 Lock of the Week", "One game you are sure about. Name the team, give the numbers behind it (power rank, roster strength, projections) and dare anyone to disagree.", _preview_lock),
        ("confidence", "📊 Confidence Rankings", "Rank every game from most to least certain, one short line each, so the order itself makes the argument.", _preview_confidence),
        ("rematch", "🔁 Rematch", "A game between two teams that already played this season (see the evidence). Say what happened last time and what is different now, using only the data.", _any_rematch),
        ("over_under", "🎰 Over/Under", "Each game's line is its projected combined score (in the evidence). For each game give the line, then over or under, with a one-line reason.", _preview_over_under),
        ("spotlight", "🔎 Player Spotlight", "The position battle that decides one game, from `position_edges`. Say which side wins it and what that does to the matchup.", _preview_spotlight),
    ],
}


def _pick(seed: str, options: list):
    """A stable choice: the same seed always picks the same option."""
    return options[int(hashlib.sha256(seed.encode()).hexdigest(), 16) % len(options)]


# Once the bracket is set, The Bracket and Next Week already walk through every game, and the playoff race is over.
BRACKET_COVERS = {"rematch", "hot_seat"}


def choose_feature(report: str, facts: dict, ctx: dict, recent: list[str], seed: str, reactions: dict | None = None) -> dict | None:
    """The one bonus segment for this post: one the data supports and the league hasn't had in its last few posts of this kind,
    though a segment the league reacted to may run again and one it ignored is passed over when anything else fits."""
    fits = []
    for name, heading, how, test in FEATURES.get(report, []):
        if name in BRACKET_COVERS and "bracket" in facts:
            continue
        evidence = test(facts, ctx)
        if evidence is not None:
            fits.append({"name": name, "heading": heading, "how": how, "evidence": evidence})
    fresh = [f for f in fits if f["name"] not in recent[-RECENT_FEATURES:]]
    if not fresh:
        fresh = [f for f in fits if f["name"] != (recent[-1] if recent else None)]
    if not fresh:
        return None
    liked, ignored = (reactions or {}).get("liked") or [], (reactions or {}).get("ignored") or []
    fresh += [f for f in fits if f["name"] == (recent[-1] if recent else None) and f not in fresh and matches(f["heading"], liked)]
    fresh = [f for f in fresh if not matches(f["heading"], ignored)] or fresh
    rematch = [f for f in fresh if f["name"] == "rematch"]
    chosen = dict(_pick(seed, rematch or fresh))
    if not chosen["evidence"]:
        del chosen["evidence"]
    return chosen


def _ran(record: dict, heading: str) -> bool:
    return bool(re.search(r"(?m)^##[^\n]*" + heading, record.get("message") or "", re.I))


def _injury_key(row: dict) -> tuple:
    return (row.get("team"), row.get("player"))


def plan_sections(report: str, facts: dict, earlier: list[dict]) -> dict:
    """Which optional sections are worth running this week, and which injuries are new."""
    out: dict = {}
    if report == "recap":
        luck = facts.get("schedule_luck")
        if luck:
            names = lambda f: tuple((f or {}).get(k) for k in ("luckiest", "unluckiest", "toughest_ahead"))  # noqa: E731
            last = (earlier[-1].get("facts") or {}).get("schedule_luck") if earlier else None
            changed = last is None or names(luck) != names(last)
            out["luck_and_schedule"] = "include" if changed or not any(_ran(r, "Luck") for r in earlier[-2:]) else "skip"
        needed = [g.get("lost_by") for g in (facts.get("last_player_needs") or {}).get("games", [])]
        needed += [t.get("lost_by") for t in (facts.get("free_agent_heroes") or {}).get("teams", [])]
        if needed:
            out["what_they_needed"] = "include" if any(x is not None and x < CLOSE_LOSS for x in needed) else "skip"
    injured = facts.get("injured_starters")
    if injured:
        last = {_injury_key(r) for r in ((earlier[-1].get("facts") or {}).get("injured_starters") or [])} if earlier else set()
        fresh = [r for r in injured if _injury_key(r) not in last]
        out["injuries"] = {"new": fresh, "repeat": [r for r in injured if _injury_key(r) in last]}
    return out


def opening_of(message: str) -> str:
    """The post's hook: the first prose line after the title."""
    lines = [x.strip() for x in (message or "").splitlines()]
    start = next((i for i, x in enumerate(lines) if x.startswith("# ")), -1)
    for x in lines[start + 1:]:
        if x and not x.startswith(("#", "```", "{{")):
            return x[:240]
    return ""


def _spotlight_of(message: str, names: list[str]) -> list[str]:
    m = re.search(r"(?ms)^##[^\n]*(?:Big Story|Game of the Week)[^\n]*\n(.*?)(?=^##|\Z)", message or "")
    return [n for n in names if m and n in m.group(1)]


def plan_week(report: str, week: int | None, facts: dict, before: list[dict], league: str, season: int, ctx: dict,
              reactions: dict | None = None) -> dict:
    if report not in FEATURES or not facts:
        return {}
    posted = [r for r in before if r.get("posted_at") and r.get("message") and r.get("writer") != "template" and r["report"] in FEATURES]
    same = [r for r in posted if r["report"] == report]
    names = [r["team"].strip() for r in facts.get("standings") or [] if r.get("team")]
    plan: dict = {"phase": season_phase(facts.get("league") or {})}
    plan["phase_focus"] = PHASES[plan["phase"]]
    feature = choose_feature(report, facts, ctx, [((r.get("variety") or {}).get("feature") or {}).get("name") for r in same], f"{league}|{season}|{report}|{week}", reactions)
    if feature:
        plan["feature"] = feature
    plan["sections"] = plan_sections(report, facts, same)
    if reactions:
        plan["reactions"] = reactions
    if posted:
        plan["recent_openings"] = [{"post": r["label"], "opening": opening_of(r["message"])} for r in posted[-RECENT_OPENINGS:] if opening_of(r["message"])]
        spot = [{"post": r["label"], "teams": t} for r in same[-RECENT_SPOTLIGHTS:] if (t := _spotlight_of(r["message"], names))]
        if spot:
            plan["recent_spotlight"] = spot
    return plan
