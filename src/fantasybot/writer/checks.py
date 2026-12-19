"""Cheap checks on AI-written posts before they go out."""

from __future__ import annotations

import bisect
import difflib
import re

DECIMAL = re.compile(r"(?<![\w.,])(\d{1,3}(?:,\d{3})+\.\d{1,2}|\d{1,4}\.\d{1,2})(?!\d)(?!\.\d)")
PLACEHOLDER = re.compile(r"\{\{[A-Z_]+\}\}")


def _numbers_in(value, out: set[float]) -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        out.add(round(abs(float(value)), 2))
    elif isinstance(value, str):
        out.update(round(float(x.replace(",", "")), 2) for x in DECIMAL.findall(value))
    elif isinstance(value, dict):
        for v in value.values():
            _numbers_in(v, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _numbers_in(v, out)


def without_old_posts(facts: dict, *also: str) -> dict:
    """The facts without the league's earlier posts (and any other `history` keys named): those are past writing, not evidence for a new claim."""
    hist, drop = facts.get("history"), {"previous_posts", *also}
    if not isinstance(hist, dict) or not drop & hist.keys():
        return facts
    return {**facts, "history": {k: v for k, v in hist.items() if k not in drop}}


def unsupported_numbers(text: str, facts: dict) -> list[str]:
    """Decimal numbers in `text` that don't match the size of any number in `facts` (allowing for rounding): posts drop the sign, as in "a 13.9-point drop"."""
    found: set[float] = set()
    _numbers_in(without_old_posts(facts, "notebook"), found)
    known = sorted(found)
    wrong = []
    for raw in DECIMAL.findall(PLACEHOLDER.sub("", text)):
        x = float(raw.replace(",", ""))
        half_unit = 0.5 * 10 ** -len(raw.split(".")[1]) + 1e-9
        i = bisect.bisect_left(known, x - half_unit)
        if not (i < len(known) and known[i] <= x + half_unit) and raw not in wrong:
            wrong.append(raw)
    return wrong


WORD_NUMBERS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen".split())}
_N = r"(\d+|" + "|".join(w for w in WORD_NUMBERS if w != "zero") + r")"
_WIN, _LOSS = r"(?:win(?:ning)?|heater|hot streak)", r"(?:los(?:ing|s)|skid|slide|slump|cold streak)"
STREAK_PATTERNS = (
    re.compile(_N + r"[- ]game (?:(?P<w>" + _WIN + r")|(?P<l>" + _LOSS + r"))(?: streak)?", re.I),
    re.compile(r"(?:(?P<w>" + _WIN + r")|(?P<l>" + _LOSS + r")) streak of " + _N, re.I),
    re.compile(r"\b(?:(?P<w>won|winning|wins)|(?P<l>lost|dropped|losing|losses))\s+" + _N + r"\s+(?:straight|consecutive|in a row|games in a row)", re.I),
    re.compile(_N + r"\s+(?:straight|consecutive)\s+(?:(?P<w>wins?)|(?P<l>losses|defeats))", re.I),
    re.compile(_N + r"\s+(?:(?P<w>wins?)|(?P<l>losses|defeats))\s+in a row", re.I),
    # A bare "three straight" or "three in a row", but not "three straight weeks" of scoring, which says nothing about winning.
    re.compile(r"(?<!won )(?<!lost )(?<!dropped )\b" + _N + r"\s+(?:straight|in a row)\b(?!\s+(?:weeks?|games? (?:with|of|over|above|under)|times|seasons?)\b)", re.I),
)


def streak_mentions(sentence: str) -> list[tuple[int, str | None]]:
    """(length, 'W'/'L'/None) for every streak a sentence claims, from digits or number words."""
    out = []
    for rx in STREAK_PATTERNS:
        for m in rx.finditer(sentence):
            num = next((g for g in m.groups() if g and (g.isdigit() or g.lower() in WORD_NUMBERS)), None)
            if num is None:
                continue
            n = int(num) if num.isdigit() else WORD_NUMBERS[num.lower()]
            d = m.groupdict()
            out.append((n, "W" if d.get("w") else "L" if d.get("l") else None))
    return list(dict.fromkeys(out))


RECORD = re.compile(r"(?<![\d.-])(\d{1,2})-(\d{1,2})(?:-(\d{1,2}))?(?!\d)(?!\.\d)(?!-\d)")
LUCKY = re.compile(r"\bluckiest\b", re.I)
CURSED = re.compile(r"\b(unluckiest|most cursed)\b", re.I)


def _norm(text: str) -> str:
    """Lowercase with curly quotes and apostrophes straightened, so "Huncho’s" matches "Huncho's"."""
    return text.lower().replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')


ABBREVIATION_END = re.compile(r"(?:^|[\s(\"'])(?:St|Jr|Sr|Mr|Mrs|Ms|Dr|Mt|Ft|vs|[A-Z])\.$|[A-Z]\.[A-Z]\.$")


def split_sentences(text: str) -> list[str]:
    """Split text (one line or one paragraph) into sentences at . ! ? followed by whitespace, but not after an abbreviation or initial, so "St. Brown Town" and "Deebo Samuel Sr." stay in one piece."""
    out: list[str] = []
    for piece in re.split(r"(?<=[.!?])\s+", text):
        if out and ABBREVIATION_END.search(out[-1]):
            out[-1] += " " + piece
        else:
            out.append(piece)
    return out


def prose_sentences(text: str) -> list[str]:
    return [x.strip() for line in re.split(r"\n+", prose(text)) for x in split_sentences(line) if x.strip()]


UNGROUNDED = ("bye week", "bye weeks", "on a bye", "bye", "weather", "snow", "rain", "windy", "touchdown", "touchdowns", "fumble", "fumbled",
              "interception", "penalty", "penalties", "ejected", "suspended", "suspension", "rested", "resting", "load management",
              "locker room", "hamstring", "concussion", "acl", "trade deadline", "primetime", "prime time", "monday night", "sunday night",
              "thursday night", "keeper", "inactive", "backup quarterback", "game-winning", "walk-off", "hail mary")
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


def _teams_in(text: str, teams: list[str]) -> list[str]:
    """Teams named in `text` as whole words, so a team called "Ice" isn't found in "twice"."""
    low = _norm(text)
    return [t for t in teams if re.search(r"(?<!\w)" + re.escape(_norm(t)) + r"(?!\w)", low)]


NOT_A_RECORD = re.compile(r"\b(?:weeks?|wks?|games?|rounds?|days?|periods?|picks?|rows?|top|seeds?)\s*$", re.I)


PRONOUN = re.compile(r"\b(they|their|they're|them|it|its|he|she)\b", re.I)
CLAUSE_SPLIT = re.compile(r"[,;:()]|\b(?:and|but|while|whereas|though|although)\b", re.I)


def unsupported_claims(text: str, facts: dict) -> list[str]:
    """Streaks, records, superlatives and invented specifics in `text` that contradict the data, one plain sentence each."""
    teams = [s["team"].strip() for s in facts.get("standings", [])]
    streaks = {s["team"].strip(): s.get("streak") for s in facts.get("standings", [])}
    luck_rows = facts.get("schedule_luck") or facts.get("luck") or []  # weekly posts: {"teams": [...]}; Wrapped: the rows
    luck = [r["team"].strip() for r in (luck_rows.get("teams", []) if isinstance(luck_rows, dict) else luck_rows)]
    records = {s["team"].strip(): s.get("record", "") for s in facts.get("standings", [])}
    standings_rows = [r for r in facts.get("standings", []) if r.get("team")]
    wrong = [f'"{w}" is not something the data says anything about; remove it' for w in ungrounded_terms(text, facts)]
    for sentence in prose_sentences(text):
        for clause in CLAUSE_SPLIT.split(sentence):
            named = _teams_in(clause, teams)
            if len(named) != 1 or PRONOUN.search(clause):
                continue
            team, have = named[0], streaks.get(named[0]) or ""
            for n, direction in streak_mentions(clause):
                if have[:1] in ("W", "L") and have[1:].isdigit() and (int(have[1:]) != n or (direction and direction != have[0])):
                    wrong.append(f'"{sentence.strip()}" (the data says {team} is on {have})')
                    break
            wl = re.match(r"(\d+)-(\d+)", records.get(team, ""))
            if wl:
                games = int(wl.group(1)) + int(wl.group(2))
                for m in RECORD.finditer(clause):
                    w, l, t = m.groups()
                    if NOT_A_RECORD.search(clause[:m.start()]):  # "weeks 1-2" is a range
                        continue
                    if f"{w}-{l}" != f"{wl.group(1)}-{wl.group(2)}" and int(w) + int(l) + int(t or 0) == games and int(w) <= 18 and int(l) <= 18:
                        wrong.append(f'"{sentence.strip()}" ({team} is {records.get(team)}, not {w}-{l})')
                        break
        named = _teams_in(sentence, teams)
        if len(named) != 1:
            continue
        team = named[0]
        pronoun = PRONOUN.search(sentence) is not None
        rec = records.get(team, "")
        low = _norm(sentence)
        if "league" in low and not pronoun:
            best = set([standings_rows[0]["team"].strip()] if standings_rows else []) | {r["team"].strip() for r in standings_rows if r.get("power_rank") == 1}
            worst = set([standings_rows[-1]["team"].strip()] if standings_rows else []) | {r["team"].strip() for r in standings_rows if r.get("power_rank") == len(standings_rows)}
            if re.search(r"\b(?:best|top) (?:team|squad|roster)\b", low) and best and team not in best:
                wrong.append(f'"{sentence.strip()}" ({" or ".join(sorted(best))} is the best team, not {team})')
            if re.search(r"\b(?:worst|weakest|bottom) (?:team|squad|roster)\b", low) and worst and team not in worst:
                wrong.append(f'"{sentence.strip()}" ({" or ".join(sorted(worst))} is the worst team, not {team})')
        sl = facts.get("schedule_luck") or {}
        if sl and not pronoun:
            for word in ("toughest", "easiest"):
                if re.search(rf"\b{word} (?:schedule|slate|road)\b", low):
                    faced, ahead = sl.get(f"{word}_faced"), sl.get(f"{word}_ahead")
                    if re.search(r"so far|already|faced|to date|has had", low):
                        ok = {faced}
                    elif re.search(r"ahead|rest of the way|remaining|still to|coming|left", low):
                        ok = {ahead}
                    else:
                        ok = {faced, ahead}
                    if team not in ok:
                        wrong.append(f'"{sentence.strip()}" (the {word} schedule is {faced} so far and {ahead} ahead, not {team})')
        if re.search(r"\b(unbeaten|undefeated|perfect record|perfect season|perfect start|(?:stay|stays|staying|still|remain|remains) perfect)\b", sentence, re.I) and re.match(r"\d+-[1-9]", rec):
            wrong.append(f'"{sentence.strip()}" ({team} is {rec}, not unbeaten)')
        if re.search(r"\bwinless\b", sentence, re.I) and re.match(r"[1-9]\d*-", rec):
            wrong.append(f'"{sentence.strip()}" ({team} is {rec}, not winless)')
        if luck and LUCKY.search(sentence) and not re.search(r"un\w*luck", sentence, re.I) and team != luck[0]:
            wrong.append(f'"{sentence.strip()}" ({luck[0]} is the luckiest team, not {team})')
        if luck and CURSED.search(sentence) and team != luck[-1]:
            wrong.append(f'"{sentence.strip()}" ({luck[-1]} is the unluckiest team, not {team})')
    return wrong


FENCE = re.compile(r"```.*?```", re.S)
BANNED_WORDS = ("delve", "tapestry", "realm", "paradigm", "embark", "testament", "robust", "comprehensive", "seamless", "leverage",
                "pivotal", "underscore", "meticulous", "cutting-edge", "game-changer", "vibrant", "bustling", "intricate", "holistic",
                "actionable", "synergy", "at its core", "ever-evolving", "landscape", "genuinely", "truly", "deeply", "incredibly", "quietly",
                "navigate", "showcase", "elevate", "crucial", "journey", "unleash", "serves as", "boasts", "utilize", "utilizes", "a significant amount")
BANNED = re.compile(r"\b(" + "|".join(re.escape(w) for w in BANNED_WORDS) + r")(?:s|d|ed|ing)?\b", re.I)
NOT_X_Y = re.compile(r"\b(?:it'?s|this is|that'?s|they'?re|he'?s|she'?s)\s+not\s+(?:just\s+|only\s+)?[^.;:\n]{2,50}?[,;:\u2014-]+\s*(?:it'?s|this is|that'?s|they'?re|he'?s|she'?s)\b"
                     r"|\b(?:isn'?t|aren'?t|wasn'?t)\s+(?:just|only|merely)\b|\b(?:isn'?t|wasn'?t|aren'?t) (?:a|an|about) [^.;\n]{2,40}?(?:[,;]\s*|\s)(?:but|it'?s)\b|"
                     r"\bnot the \w+,? not the \w+", re.I)
HOOKS = re.compile(r"here(?:'s| is) the thing|the catch\?|the truth\?|plot twist|\bhonestly\?|\bspoiler\b|let'?s break (?:this|it) down|here'?s what you need to know|"
                   r"great question|i hope this helps|let me know|let'?s be honest|buckle up|in conclusion|let'?s dive in|stay tuned|hey everyone|more than just a|"
                   r"less a \w+ than a|not just \w+[,;] (?:they|he|she|it)(?:'re| are| is)", re.I)


def prose(text: str) -> str:
    """The text without code blocks (tables) and placeholders."""
    return PLACEHOLDER.sub("", FENCE.sub("", text))


def outside_fences(text: str, fn) -> str:
    """`fn` applied to the prose between code blocks; the blocks (tables) are left alone."""
    return "".join(x if x.startswith("```") else fn(x) for x in re.split(r"(```.*?```)", text, flags=re.S))


STOCK_LINES = re.compile(r"faith is a virtue|covers a lot of sins|\b(\d{1,2}-\d{1,2}) is still \1\b|that is a lot of rope", re.I)


def style_tells(text: str, facts: dict | None = None) -> list[str]:
    """Plain descriptions of AI-sounding patterns found in the prose (not in the tables)."""
    p, found = _norm(prose(text)), []
    dashes = len(re.findall(r"[\u2014\u2015]|&mdash;|(?<![\d])[\u2013](?![\d])|\s--\s|\w--\w", p))
    if dashes:
        found.append(f"{dashes} dashes: use commas, colons, parentheses or separate sentences")
    bold = len(re.findall(r"\*\*[^*\n]+\*\*", p))
    limit = 3 + len((facts or {}).get("playoff_alerts") or [])
    if bold > limit:
        found.append(f"{bold} bold phrases: keep bold to at most {limit}")
    from .guards import _team_names  # guards builds on this module

    unnamed = p
    for n in _team_names(facts or {}):
        unnamed = unnamed.replace(_norm(n), " ")
    for m in BANNED.finditer(unnamed):
        found.append(f'the word "{m.group(0)}"')
    for m in NOT_X_Y.finditer(p):
        found.append(f'a "not X, it\'s Y" frame: "{m.group(0)[:60]}"')
    leaks = field_name_leaks(text, facts)
    if leaks:
        found.append("data field names in the text (" + ", ".join(leaks[:4]) + "): say them in plain words, never as variable names or in backticks")
    for m in HOOKS.finditer(p):
        found.append(f'a hook or chat ritual: "{m.group(0)}"')
    for m in STOCK_LINES.finditer(p):
        found.append(f'"{m.group(0)}" copies an example line from the style guide: write a new joke')
    seen: list[str] = []
    return [x for x in found if not (x in seen or seen.append(x))][:12]


ECHO_NUMBER = re.compile(DECIMAL.pattern + r"|(?<![\w.])\d{1,3}%")
ECHO_SECTIONS = 3


def echoed_numbers(text: str) -> list[str]:
    """Numbers the prose repeats in three or more sections (the reminders repeat on purpose)."""
    where: dict[str, list[str]] = {}
    for part in re.split(r"(?m)^(?=## )", prose(text)):
        heading, _, body = part.partition("\n") if part.startswith("## ") else ("the opening", "", part)
        heading = heading.lstrip("# ").strip()
        if "Reminder" in heading:
            continue
        for m in ECHO_NUMBER.finditer(body):
            sections = where.setdefault(m.group(0), [])
            if heading not in sections:
                sections.append(heading)
    return [f'{n} in {", ".join(s)}' for n, s in where.items() if len(s) >= ECHO_SECTIONS][:5]


def overlong(text: str, limit: int | None) -> list[str]:
    """The prose's length, when it runs past the report's limit."""
    n = len(prose(text).strip())
    return [f"{n:,} characters of writing against a limit of {limit:,}"] if limit and n > limit else []


def strip_em_dashes(text: str) -> str:
    """Safety net: dashes used as punctuation (em, en, horizontal bar, "--", &mdash;) become commas, or a space after existing punctuation; number ranges get a plain hyphen; code blocks are left alone and lines are never merged."""
    def fix(part: str) -> str:
        part = part.replace("&mdash;", "\u2014").replace("&ndash;", "\u2013")
        part = re.sub(r"(?<=\d)[ \t]*[\u2013\u2212][ \t]*(?=\d)", "-", part)
        part = re.sub(r"(?<=\s)\u2212(?=\d)", "-", part)
        return re.sub(r"([.!?,;:])?[ \t]*(?:[\u2014\u2015]|\u2013|--)[ \t]*", lambda m: (m.group(1) + " ") if m.group(1) else ", ", part)

    return outside_fences(text, fix)


FILLER = re.compile(r"\b(quietly|genuinely|truly|deeply|incredibly)\b,?[ \t]*", re.I)


def strip_filler(text: str, names: list[str] = ()) -> str:
    """Safety net: the empty intensifiers the style rules ban are removed (never from inside a name), and the next word
    keeps the capital when the removed word started a sentence."""
    def fix(part: str) -> str:
        saved: list[str] = []

        def mask(m: re.Match) -> str:
            saved.append(m.group(0))
            return f"\x00{len(saved) - 1}\x00"

        for n in sorted(names, key=len, reverse=True):
            part = re.sub(re.escape(n), mask, part)

        def drop(m: re.Match) -> str:
            starts = re.search(r"(?:^|[.!?]\s+|\n)[*_#>\s]*$", part[:m.start()]) is not None
            return "\x01" if starts and m.group(1)[0].isupper() else ""

        out = FILLER.sub(drop, part)
        out = re.sub("\x01([a-z])", lambda m: m.group(1).upper(), out).replace("\x01", "")
        return re.sub("\x00(\\d+)\x00", lambda m: saved[int(m.group(1))], out)

    return outside_fences(text, fix)


FIELD_NAME = re.compile(r"\b[a-z]+(?:_[a-z0-9]+)+\b")
BACKTICKED = re.compile(r"`([^`\n]+)`")
PLAIN_NAMES = {
    "avg_score": "average score", "power_rank": "power rank", "power_move": "power rank move", "standing_move": "standings move",
    "playoff_pct": "playoff odds", "top_seed_pct": "top-seed odds", "win_now_rank": "win-now rank", "future_rank": "future rank",
    "win_now_score": "win-now score", "future_score": "future score", "roster_strength_pct": "roster strength", "roster_trend_30d": "roster trend",
    "faced_rank": "schedule rank so far", "ahead_rank": "schedule rank ahead", "faced_avg": "average opponent score so far",
    "ahead_avg": "average opponent score ahead", "ahead_strength_pct": "opponent roster strength ahead", "points_left": "points left on the bench", "efficiency_pct": "lineup efficiency",
    "fills_a_need": "fills a need", "age_move": "age move", "faab_spent": "FAAB spent", "all_play": "all-play record",
    "expected_wins": "expected wins", "last3_avg": "last-three-week average", "points_for": "points for", "points_against": "points against",
    "power_change": "power rank move", "streak_plain": "streak", "playoff_status": "playoff status",
    "rank_in_3_years": "rank in three years", "change_in_3_years_pct": "three-year change", "aging_share_pct": "share of the roster past its prime",
}


NAME_KEYED = {"picks_by_team", "trends_by_team", "moves_by_team"}


def _fact_keys(facts: dict | None) -> set[str]:
    """The facts' snake_case and camelCase keys, plus the names in PLAIN_NAMES."""
    keys = set(PLAIN_NAMES)

    def walk(v, parent=""):
        if isinstance(v, dict):
            for k, x in v.items():
                if isinstance(k, str) and parent not in NAME_KEYED and ("_" in k or (re.search(r"[a-z][A-Z]", k) and k[0].islower())):
                    keys.add(k)
                walk(x, k)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x, parent)

    if facts:
        walk(facts)
    return keys - _string_values(facts)


def _string_values(facts) -> set[str]:
    """Every string the facts hold: a team called big_daddy_dan is a name, not a field."""
    out: set[str] = set()

    def walk(v):
        if isinstance(v, str):
            out.add(v.strip())
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)

    walk(facts)
    return out


def _known_keys(facts: dict | None) -> set[str]:
    return {k for k in _fact_keys(facts) if "_" in k}


def _squash(word: str) -> str:
    return re.sub(r"[^a-z0-9]", "", word.lower())


def key_leaks(text: str, facts: dict) -> list[str]:
    """The data's snake_case or camelCase keys written out in any form."""
    keys = {k for k in map(_squash, _fact_keys(facts)) if len(k) >= 7}
    p = prose(text)
    found = [m.group(0) for m in re.finditer(r"[A-Za-z][A-Za-z0-9_\-]{6,}", p) if not english_compound(m.group(0)) and _squash(m.group(0)) in keys]
    found += re.findall(r"\b[a-z_]+\[\d+\](?:\.\w+)?", p)
    return list(dict.fromkeys(found))[:8]


def field_name_leaks(text: str, facts: dict | None = None) -> list[str]:
    p = prose(text)
    known = _known_keys(facts)
    found = [m.group(0) for m in FIELD_NAME.finditer(p) if m.group(0) in known]
    found += key_leaks(text, facts or {})
    found += [f"`{m.group(1)}`" for m in BACKTICKED.finditer(p)]
    return list(dict.fromkeys(found))[:8]


def english_compound(word: str) -> bool:
    """`all-play` or `free-agent`: one hyphen, no underscore, camelCase or capitals is ordinary English, not a data key."""
    return word.count("-") == 1 and "_" not in word and not re.search(r"[a-z][A-Z]", word) and not word.isupper()


def humanize_fields(text: str, facts: dict | None = None) -> str:
    """Safety net: any data field name left in the prose, in any shape (snake_case, camelCase, SCREAMING_CASE, hyphenated), becomes plain words, and backticks are dropped (tables are untouched)."""
    known = {_squash(k): k for k in _known_keys(facts) if len(_squash(k)) >= 7}

    def plain(m: re.Match) -> str:
        key = None if english_compound(m.group(0)) else known.get(_squash(m.group(0)))
        return PLAIN_NAMES.get(key, key.replace("_", " ")) if key else m.group(0)

    return outside_fences(text, lambda part: re.sub(r"[A-Za-z][A-Za-z0-9_\-]{6,}", plain, BACKTICKED.sub(lambda m: m.group(1), part)))


REPEAT_FILLER = {"t", "n", "the", "a", "an", "of", "to", "and", "in", "on", "at", "for", "is", "are", "was", "were", "has", "have", "it", "its", "that", "this", "with", "by", "as", "from", "but", "vs", "their", "they"}


def _tokens(text: str, names: list[str]) -> list[str]:
    """Words with team names and numbers blanked out, so "Team A beat Team B 120.5 to 100.0" and the same line next week match."""
    t = _norm(text)
    for n in sorted(names, key=len, reverse=True):
        t = t.replace(_norm(n), " T ")
    return re.sub(r"\d+(?:[.,]\d+)?%?", "N", re.sub(r"[^\w%.' ]+", " ", t)).replace(".", " ").split()


def _body(text: str) -> str:
    """The prose without tables, placeholders, headings and the reminders section (which repeats on purpose)."""
    t = re.sub(r"(?ms)^##[^\n]*Reminder.*?(?=^##|\Z)", "", prose(text))
    return "\n".join(x for x in t.splitlines() if x.strip() and not x.lstrip().startswith("#"))


def repetition_problems(text: str, facts: dict, min_run: int = 7) -> list[str]:
    """Where this draft repeats the league's earlier posts: the same opening, or the same long phrases."""
    hist = facts.get("history") or {}
    variety = hist.get("variety") or {}
    if not variety:
        return []
    from ..analysis.variety import opening_of

    names = sorted({r["team"].strip() for r in facts.get("standings") or [] if r.get("team")} |
                   {r["owner"].strip() for r in facts.get("standings") or [] if len(r.get("owner") or "") >= 5}, key=len, reverse=True)
    out = []
    mine = _tokens(opening_of(text), names)
    for o in variety.get("recent_openings") or []:
        theirs = _tokens(o.get("opening") or "", names)
        if len(mine) >= 5 and len(theirs) >= 5 and (mine[:5] == theirs[:5] or difflib.SequenceMatcher(None, mine, theirs).ratio() >= 0.7):
            out.append(f"the opening line is the same kind of sentence as the {o['post']} opening (\"{o['opening'][:80]}\"): open a different way")
            break
    mine = _tokens(_body(text), names)
    earlier = [_tokens(_body(p.get("text") or ""), names) for p in hist.get("previous_posts") or []]
    seen = {tuple(t[i:i + min_run]) for t in earlier for i in range(len(t) - min_run + 1)}
    runs, run = [], []
    for i in range(len(mine) - min_run + 1):
        if tuple(mine[i:i + min_run]) in seen:
            run = run + [i] if run and run[-1] == i - 1 else [i]
            if len(run) == 1:
                runs.append(run)
            else:
                runs[-1] = run
        else:
            run = []
    real = [r for r in runs if sum(w not in REPEAT_FILLER for w in mine[r[0]:r[-1] + min_run]) >= 7]
    if len(real) >= 2 or any(len(r) + min_run - 1 >= 14 for r in real):
        shown = [" ".join(mine[r[0]:r[-1] + min_run]) for r in real[:2]]
        out.append("it repeats whole phrases from an earlier post (" + "; ".join(f'"{x}"' for x in shown) + "): say them a new way")
    return out
