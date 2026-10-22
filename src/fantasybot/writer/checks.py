"""Cheap checks on AI-written posts before they go out."""

from __future__ import annotations

import re

# Decimal numbers (scores, averages, odds like 123.4 or 45.25). Whole numbers are left alone:
# they include ranks, weeks, records and counts the model legitimately derives.
DECIMAL = re.compile(r"(?<![\w.])(\d{1,4}\.\d{1,2})(?![\d.])")
PLACEHOLDER = re.compile(r"\{\{[A-Z_]+\}\}")


def _numbers_in(value, out: set[float]) -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        out.add(round(float(value), 2))
    elif isinstance(value, str):
        out.update(round(float(x), 2) for x in DECIMAL.findall(value))
    elif isinstance(value, dict):
        for v in value.values():
            _numbers_in(v, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _numbers_in(v, out)


def unsupported_numbers(text: str, facts: dict) -> list[str]:
    """Decimal numbers in `text` that don't match any number in `facts` (allowing for rounding)."""
    known: set[float] = set()
    _numbers_in(facts, known)
    wrong = []
    for raw in DECIMAL.findall(PLACEHOLDER.sub("", text)):
        x = float(raw)
        half_unit = 0.5 * 10 ** -len(raw.split(".")[1]) + 1e-9  # 45.25 may be written 45.2 or 45.3
        if not any(abs(k - x) <= half_unit for k in known) and raw not in wrong:
            wrong.append(raw)
    return wrong


STREAK = re.compile(r"(\d+)[- ]game (win(?:ning)?|los(?:ing|s)) streak|(win(?:ning)?|los(?:ing|s)) streak of (\d+)|(\d+) (?:straight|consecutive) (wins?|losses|losses?)|(\d+) in a row", re.I)
LUCKY = re.compile(r"\bluckiest\b", re.I)
CURSED = re.compile(r"\b(unluckiest|most cursed|cursed)\b", re.I)


def _norm(text: str) -> str:
    """Lowercase with curly quotes and apostrophes straightened, so "Huncho’s" matches "Huncho's"."""
    return text.lower().replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", PLACEHOLDER.sub("", text)) if s.strip()]


# Specifics the data never contains. If the post uses one and the data doesn't mention it at all, it was made up.
UNGROUNDED = ("bye week", "bye weeks", "on a bye", "bye", "weather", "snow", "rain", "windy", "touchdown", "touchdowns", "fumble", "fumbled",
              "interception", "penalty", "penalties", "overtime", "ejected", "suspended", "suspension", "contract", "rested", "resting",
              "load management", "revenge", "rivalry", "locker room", "hamstring", "concussion", "ankle", "knee", "trade deadline", "waiver wire")
UNGROUNDED_RE = re.compile(r"\b(" + "|".join(re.escape(w) for w in UNGROUNDED) + r")\b", re.I)


def ungrounded_terms(text: str, facts: dict) -> list[str]:
    """Words for things the data can't know (byes, weather, plays, body parts) used in the prose but absent from the data."""
    import json

    data = json.dumps(facts).lower()
    seen = []
    for m in UNGROUNDED_RE.finditer(prose(text)):
        w = m.group(0).lower()
        if w not in data and w not in seen:
            seen.append(w)
    return seen


def unsupported_claims(text: str, facts: dict) -> list[str]:
    """Streak lengths and luck superlatives in `text` that contradict the data, one plain sentence each."""
    teams = [s["team"].strip() for s in facts.get("standings", [])]
    streaks = {s["team"].strip(): s.get("streak") for s in facts.get("standings", [])}
    luck = [r["team"].strip() for r in (facts.get("schedule_luck") or facts.get("luck") or {}).get("teams", [])]
    records = {s["team"].strip(): s.get("record", "") for s in facts.get("standings", [])}
    wrong = [f'"{w}" is not something the data says anything about; remove it' for w in ungrounded_terms(text, facts)]
    for sentence in _sentences(text):
        named = [t for t in teams if _norm(t) in _norm(sentence)]
        if len(named) != 1:
            continue  # only judge sentences about exactly one team
        team = named[0]
        # "They're on a 2-game skid" about the team named in the sentence before is ambiguous: don't judge pronoun sentences
        pronoun = re.search(r"\b(they|their|they're|them|it|its|he|she)\b", sentence, re.I) is not None
        for m in ([] if pronoun else STREAK.finditer(sentence)):
            n = next((int(g) for g in (m.group(1), m.group(4), m.group(5), m.group(7)) if g), None)
            have = streaks.get(team) or ""
            kind = (m.group(2) or m.group(3) or m.group(6) or "").lower()
            want_win = kind.startswith("win")
            if n and have[:1] in "WL" and have[1:].isdigit() and (int(have[1:]) != n or (have[0] == "W") != want_win):
                wrong.append(f'"{sentence.strip()}" (the data says {team} is on {have})')
        rec = records.get(team, "")
        if re.search(r"\b(unbeaten|undefeated|perfect record|perfect season|perfect start|(?:stay|stays|staying|still|remain|remains) perfect)\b", sentence, re.I) and re.match(r"\d+-[1-9]", rec):
            wrong.append(f'"{sentence.strip()}" ({team} is {rec}, not unbeaten)')
        if re.search(r"\bwinless\b", sentence, re.I) and re.match(r"[1-9]\d*-", rec):
            wrong.append(f'"{sentence.strip()}" ({team} is {rec}, not winless)')
        if luck and LUCKY.search(sentence) and not re.search(r"un\w*luck", sentence, re.I) and team != luck[0]:
            wrong.append(f'"{sentence.strip()}" ({luck[0]} is the luckiest team, not {team})')
        if luck and CURSED.search(sentence) and team != luck[-1]:
            wrong.append(f'"{sentence.strip()}" ({luck[-1]} is the unluckiest team, not {team})')
    return wrong


# --- writing style: the tells that make a post read like AI (see prompts/_style.md) ---------------------------

FENCE = re.compile(r"```.*?```", re.S)
BANNED_WORDS = ("delve", "tapestry", "realm", "paradigm", "embark", "testament", "robust", "comprehensive", "seamless", "leverage",
                "pivotal", "underscore", "meticulous", "cutting-edge", "game-changer", "vibrant", "bustling", "intricate", "holistic",
                "actionable", "synergy", "at its core", "ever-evolving", "landscape", "genuinely", "truly", "deeply", "incredibly")
BANNED = re.compile(r"\b(" + "|".join(re.escape(w) for w in BANNED_WORDS) + r")(?:s|d|ed|ing)?\b", re.I)
NOT_X_Y = re.compile(r"\b(?:it'?s|this is|that'?s|they'?re|he'?s|she'?s)\s+not\s+(?:just\s+|only\s+)?[^.;:\n]{2,50}?[,;:\u2014-]+\s*(?:it'?s|this is|that'?s|they'?re|he'?s|she'?s)\b"
                     r"|\b(?:isn'?t|aren'?t|wasn'?t)\s+(?:just|only|merely)\b", re.I)
HOOKS = re.compile(r"here'?s the thing|the catch\?|plot twist|\bhonestly\?|\bspoiler\b|let'?s break (?:this|it) down|here'?s what you need to know|"
                   r"great question|i hope this helps|let me know if", re.I)


def prose(text: str) -> str:
    """The text without code blocks (tables) and placeholders."""
    return PLACEHOLDER.sub("", FENCE.sub("", text))


def style_tells(text: str) -> list[str]:
    """Plain descriptions of AI-sounding patterns found in the prose (not in the tables)."""
    p, found = prose(text), []
    dashes = p.count("\u2014") + len(re.findall(r"\s--\s", p))
    if dashes:
        found.append(f"{dashes} em dashes: use commas, colons, parentheses or separate sentences")
    bold = len(re.findall(r"\*\*[^*\n]+\*\*", p))
    if bold > 4:
        found.append(f"{bold} bold phrases: keep bold to a few key spots")
    for m in BANNED.finditer(p):
        found.append(f'the word "{m.group(0)}"')
    for m in NOT_X_Y.finditer(p):
        found.append(f'a "not X, it\'s Y" frame: "{m.group(0)[:60]}"')
    leaks = field_name_leaks(text)
    if leaks:
        found.append("data field names in the text (" + ", ".join(leaks[:4]) + "): say them in plain words, never as variable names or in backticks")
    for m in HOOKS.finditer(p):
        found.append(f'a hook or chat ritual: "{m.group(0)}"')
    seen: list[str] = []
    return [x for x in found if not (x in seen or seen.append(x))][:12]


def strip_em_dashes(text: str) -> str:
    """Safety net: any em dash left in the prose becomes a comma (code blocks are left alone)."""
    parts = re.split(r"(```.*?```)", text, flags=re.S)
    return "".join(x if x.startswith("```") else re.sub(r"\s*\u2014\s*|\s+--\s+", ", ", x) for x in parts)


# --- field names: the data's variable names are for the writer, never for the reader --------------------------

FIELD_NAME = re.compile(r"\b[a-z]+(?:_[a-z0-9]+)+\b")
BACKTICKED = re.compile(r"`([^`\n]+)`")
PLAIN_NAMES = {
    "avg_score": "average score", "power_rank": "power rank", "power_move": "power rank move", "standing_move": "standings move",
    "playoff_pct": "playoff odds", "top_seed_pct": "top-seed odds", "win_now_rank": "win-now rank", "future_rank": "future rank",
    "win_now_score": "win-now score", "future_score": "future score", "roster_strength_pct": "roster strength", "roster_trend_30d": "roster trend",
    "faced_rank": "schedule rank so far", "ahead_rank": "schedule rank ahead", "faced_avg": "average opponent score so far",
    "ahead_avg": "average opponent score ahead", "points_left": "points left on the bench", "efficiency_pct": "lineup efficiency",
    "fills_a_need": "fills a need", "age_move": "age move", "faab_spent": "FAAB spent", "all_play": "all-play record",
    "expected_wins": "expected wins", "last3_avg": "last-three-week average", "points_for": "points for", "points_against": "points against",
    "rank_change": "standings move", "power_change": "power rank move", "streak_plain": "streak", "playoff_status": "playoff status",
    "rank_in_3_years": "rank in three years", "change_in_3_years_pct": "three-year change", "aging_share_pct": "share of the roster past its prime",
}


def field_name_leaks(text: str) -> list[str]:
    """Variable names or code formatting in the prose: snake_case words, or anything in backticks."""
    p = prose(text)
    found = [m.group(0) for m in FIELD_NAME.finditer(p)] + [f"`{m.group(1)}`" for m in BACKTICKED.finditer(p)]
    return list(dict.fromkeys(found))[:8]


def humanize_fields(text: str) -> str:
    """Safety net: any data field name left in the prose becomes plain words, and backticks are dropped (tables are untouched)."""
    def plain(m: re.Match) -> str:
        return PLAIN_NAMES.get(m.group(0), m.group(0).replace("_", " "))

    parts = re.split(r"(```.*?```)", text, flags=re.S)
    out = []
    for part in parts:
        if part.startswith("```"):
            out.append(part)
            continue
        part = BACKTICKED.sub(lambda m: FIELD_NAME.sub(plain, m.group(1)), part)
        out.append(FIELD_NAME.sub(plain, part))
    return "".join(out)
