"""A variety plan for each weekly post, so the recap and preview stop reading like the same template every week.

The writer only sees its last couple of posts, so it can't notice that it opened the same way three weeks running or gave the same
team the spotlight again. This module looks at the league's own earlier posts (never another league's) and the week's facts, and
decides things the code can decide: one bonus segment to feature, which optional sections are worth running, what the season is
asking for right now, and what to avoid repeating. Everything here is a plain fact about the data or about earlier posts; the
writer still supplies the words.

The plan is deterministic: the same league, season, report and week always give the same plan, so rerunning a week is stable."""

from __future__ import annotations

import hashlib
import re

RECENT_FEATURES = 3  # a bonus segment isn't picked again within this many posts of the same kind
RECENT_OPENINGS = 6  # earlier posts whose opening lines the writer is shown, to avoid
RECENT_SPOTLIGHTS = 3  # earlier posts whose spotlight teams the writer is shown, to rotate


# --- the season phase --------------------------------------------------------------------------------------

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
        rounds = max(1, ((league.get("playoff_teams") or 6) - 1).bit_length())  # a two-week final would make the last round start a week later
        return "championship" if week >= reg + rounds else "playoffs"
    left = league.get("weeks_left_in_regular_season")
    left = reg - week if left is None else left
    if left <= 4:
        return "stretch_run"
    return "opening" if week <= 3 else "midseason"


# --- bonus segments ----------------------------------------------------------------------------------------
# Each: name, suggested heading, how to write it (naming the real fields to use), and a test of whether this week's data supports it.
# The test returns evidence (a list of plain facts, possibly empty) or None when the segment doesn't fit this week.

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


def _hook_angles(facts: dict) -> set[str]:
    return {h.get("angle") for h in facts.get("story_hooks") or []}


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


def _preview_upset(facts, ctx):
    return [] if _hook_angles(facts) & {"a mismatch", "hot against cold", "where the lineups differ"} else None


def _preview_confidence(facts, ctx):
    return [] if len(facts.get("matchups") or []) >= 4 else None


def _preview_over_under(facts, ctx):
    games = facts.get("matchups") or []
    return [] if games and all(g.get("home", {}).get("projected") and g.get("away", {}).get("projected") for g in games) else None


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
        ("upset", "💥 Upset Special", "One underdog with a real case: a position edge, a hot streak against a cold one, or playoff odds that make it matter. Pick them and say why it is more than a hunch.", _preview_upset),
        ("confidence", "📊 Confidence Rankings", "Rank every game from most to least certain, one short line each, so the order itself makes the argument.", _preview_confidence),
        ("rematch", "🔁 Rematch", "A game between two teams that already played this season (see the evidence). Say what happened last time and what is different now, using only the data.", _any_rematch),
        ("over_under", "🎰 Over/Under", "A call on each game's projected combined score (add the two `projected` numbers): over or under, with a one-line reason. Skip games without a projection.", _preview_over_under),
        ("spotlight", "🔎 Player Spotlight", "The position battle that decides one game, from `position_edges`. Say which side wins it and what that does to the matchup.", _preview_spotlight),
    ],
}


def _pick(seed: str, options: list):
    """A stable choice: the same seed always picks the same option."""
    return options[int(hashlib.sha256(seed.encode()).hexdigest(), 16) % len(options)]


def choose_feature(report: str, facts: dict, ctx: dict, recent: list[str], seed: str) -> dict | None:
    """The one bonus segment for this post: one the data supports and the league hasn't had in its last few posts of this kind."""
    fits = []
    for name, heading, how, test in FEATURES.get(report, []):
        evidence = test(facts, ctx)
        if evidence is not None:
            fits.append({"name": name, "heading": heading, "how": how, "evidence": evidence})
    fresh = [f for f in fits if f["name"] not in recent[-RECENT_FEATURES:]]
    if not fresh:
        fresh = [f for f in fits if f["name"] != (recent[-1] if recent else None)]  # everything was used lately: at least not the very last one
    if not fresh:
        return None
    rematch = [f for f in fresh if f["name"] == "rematch"]  # a rematch is news: take it when there is one
    chosen = dict(_pick(seed, rematch or fresh))
    if not chosen["evidence"]:
        del chosen["evidence"]
    return chosen


# --- optional sections -------------------------------------------------------------------------------------

def _ran(record: dict, heading: str) -> bool:
    return bool(re.search(r"(?m)^##[^\n]*" + heading, record.get("message") or "", re.I))


def _injury_key(row: dict) -> tuple:
    return (row.get("team"), row.get("player"))


def plan_sections(report: str, facts: dict, earlier: list[dict]) -> dict:
    """Which optional sections are worth running this week, and which injuries are new. `earlier` is the league's posted posts of
    this kind, oldest first."""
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
            close = any(x is not None and x < 10 for x in needed)
            out["what_they_needed"] = "include" if close or not (earlier and _ran(earlier[-1], "What They Needed")) else "skip"
    injured = facts.get("injured_starters")
    if injured:
        last = {_injury_key(r) for r in ((earlier[-1].get("facts") or {}).get("injured_starters") or [])} if earlier else set()
        fresh = [r for r in injured if _injury_key(r) not in last]
        out["injuries"] = {"new": fresh, "repeat": [r for r in injured if _injury_key(r) in last]}
    return out


# --- what earlier posts did --------------------------------------------------------------------------------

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


def plan_week(report: str, week: int | None, facts: dict, before: list[dict], league: str, season: int, ctx: dict) -> dict:
    """The variety plan for this post. `before` is this league's own earlier records, oldest first; `ctx` is the history context so far."""
    if report not in FEATURES or not facts:
        return {}
    posted = [r for r in before if r.get("posted_at") and r.get("message") and r.get("writer") != "template" and r["report"] in FEATURES]
    same = [r for r in posted if r["report"] == report]
    names = [r["team"].strip() for r in facts.get("standings") or [] if r.get("team")]
    plan: dict = {"phase": season_phase(facts.get("league") or {})}
    plan["phase_focus"] = PHASES[plan["phase"]]
    feature = choose_feature(report, facts, ctx, [((r.get("variety") or {}).get("feature") or {}).get("name") for r in same], f"{league}|{season}|{report}|{week}")
    if feature:
        plan["feature"] = feature
    plan["sections"] = plan_sections(report, facts, same)
    if posted:
        plan["recent_openings"] = [{"post": r["label"], "opening": opening_of(r["message"])} for r in posted[-RECENT_OPENINGS:] if opening_of(r["message"])]
        spot = [{"post": r["label"], "teams": t} for r in same[-RECENT_SPOTLIGHTS:] if (t := _spotlight_of(r["message"], names))]
        if spot:
            plan["recent_spotlight"] = spot
    return plan
