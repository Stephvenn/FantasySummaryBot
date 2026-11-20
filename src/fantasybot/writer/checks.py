"""Cheap checks on AI-written posts before they go out."""

from __future__ import annotations

import difflib
import re

# Decimal numbers (scores, averages, odds like 123.4 or 45.25). Whole numbers are left alone:
# they include ranks, weeks, records and counts the model legitimately derives.
DECIMAL = re.compile(r"(?<![\w.])(\d{1,4}\.\d{1,2})(?!\d)(?!\.\d)")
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


WORD_NUMBERS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen".split())}
_N = r"(\d+|" + "|".join(w for w in WORD_NUMBERS if w != "zero") + r")"
_WIN, _LOSS = r"(?:win(?:ning)?|heater|hot streak)", r"(?:los(?:ing|s)|skid|slide|slump|cold streak)"
STREAK_PATTERNS = (  # (regex, direction group or fixed direction)
    (re.compile(_N + r"[- ]game (?:(?P<w>" + _WIN + r")|(?P<l>" + _LOSS + r"))(?: streak)?", re.I), None),
    (re.compile(r"(?:(?P<w>" + _WIN + r")|(?P<l>" + _LOSS + r")) streak of " + _N, re.I), None),
    (re.compile(r"\b(?:(?P<w>won|winning|wins)|(?P<l>lost|dropped|losing|losses))\s+" + _N + r"\s+(?:straight|consecutive|in a row|games in a row)", re.I), None),
    (re.compile(_N + r"\s+(?:straight|consecutive)\s+(?:(?P<w>wins?)|(?P<l>losses|defeats))", re.I), None),
    (re.compile(_N + r"\s+(?:(?P<w>wins?)|(?P<l>losses|defeats))\s+in a row", re.I), None),
    (re.compile(r"(?<!won )(?<!lost )(?<!dropped )\b" + _N + r"\s+(?:straight|in a row)\b", re.I), None),
)


def streak_mentions(sentence: str) -> list[tuple[int, str | None]]:
    """(length, 'W'/'L'/None) for every streak a sentence claims, from digits or number words."""
    out = []
    for rx, _ in STREAK_PATTERNS:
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
CURSED = re.compile(r"\b(unluckiest|most cursed|cursed)\b", re.I)


def _norm(text: str) -> str:
    """Lowercase with curly quotes and apostrophes straightened, so "Huncho’s" matches "Huncho's"."""
    return text.lower().replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')


# A piece that ends like this is not the end of a sentence: "St.", "Jr.", "vs.", or an initial ("A." in "A.B Lucas", "J." in "D.J.").
ABBREVIATION_END = re.compile(r"(?:^|[\s(\"'])(?:St|Jr|Sr|Mr|Mrs|Ms|Dr|Mt|Ft|vs|[A-Z])\.$|[A-Z]\.[A-Z]\.$")


def split_sentences(text: str) -> list[str]:
    """Split text (one line or one paragraph) into sentences at . ! ? followed by whitespace, but not after an abbreviation or
    initial, so "St. Brown Town" and "Deebo Samuel Sr." stay in one piece."""
    out: list[str] = []
    for piece in re.split(r"(?<=[.!?])\s+", text):
        if out and ABBREVIATION_END.search(out[-1]):
            out[-1] += " " + piece
        else:
            out.append(piece)
    return out


def _sentences(text: str) -> list[str]:
    return [s for line in re.split(r"\n+", prose(text)) for s in split_sentences(line) if s.strip()]


# Specifics the data never contains. If the post uses one and the data doesn't mention it at all, it was made up.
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
    return [t for t in teams if _norm(t) in _norm(text)]


PRONOUN = re.compile(r"\b(they|their|they're|them|it|its|he|she)\b", re.I)
CLAUSE_SPLIT = re.compile(r"[,;:()]|\b(?:and|but|while|whereas|though|although)\b", re.I)


def unsupported_claims(text: str, facts: dict) -> list[str]:
    """Streaks, records, superlatives and invented specifics in `text` that contradict the data, one plain sentence each."""
    teams = [s["team"].strip() for s in facts.get("standings", [])]
    streaks = {s["team"].strip(): s.get("streak") for s in facts.get("standings", [])}
    luck = [r["team"].strip() for r in (facts.get("schedule_luck") or facts.get("luck") or {}).get("teams", [])]
    records = {s["team"].strip(): s.get("record", "") for s in facts.get("standings", [])}
    standings_rows = [r for r in facts.get("standings", []) if r.get("team")]
    wrong = [f'"{w}" is not something the data says anything about; remove it' for w in ungrounded_terms(text, facts)]
    for sentence in _sentences(text):
        # Streaks and records are judged one clause at a time, so "Big D lost two straight, BearsFan27 lost three" pins each to its own team.
        for clause in CLAUSE_SPLIT.split(sentence):
            named = _teams_in(clause, teams)
            if len(named) != 1 or PRONOUN.search(clause):  # a pronoun points at a team named elsewhere: don't guess
                continue
            team, have = named[0], streaks.get(named[0]) or ""
            for n, direction in streak_mentions(clause):
                if have[:1] in ("W", "L") and have[1:].isdigit() and (int(have[1:]) != n or (direction and direction != have[0])):
                    wrong.append(f'"{sentence.strip()}" (the data says {team} is on {have})')
                    break
            wl = re.match(r"(\d+)-(\d+)", records.get(team, ""))
            if wl:
                games = int(wl.group(1)) + int(wl.group(2))
                for w, l, t in RECORD.findall(clause):
                    if f"{w}-{l}" != f"{wl.group(1)}-{wl.group(2)}" and int(w) + int(l) + int(t or 0) == games and int(w) <= 18 and int(l) <= 18:
                        wrong.append(f'"{sentence.strip()}" ({team} is {records.get(team)}, not {w}-{l})')
                        break
        named = _teams_in(sentence, teams)
        if len(named) != 1:
            continue  # the rest is judged only for sentences about exactly one team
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


# --- writing style: the tells that make a post read like AI (see prompts/_style.md) ---------------------------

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


def style_tells(text: str, facts: dict | None = None) -> list[str]:
    """Plain descriptions of AI-sounding patterns found in the prose (not in the tables)."""
    p, found = _norm(prose(text)), []
    dashes = len(re.findall(r"[\u2014\u2015]|&mdash;|(?<![\d])[\u2013](?![\d])|\s--\s|\w--\w", p))
    if dashes:
        found.append(f"{dashes} dashes: use commas, colons, parentheses or separate sentences")
    bold = len(re.findall(r"\*\*[^*\n]+\*\*", p))
    limit = 3 + len((facts or {}).get("playoff_alerts") or [])  # playoff alerts are the one place bold lines are asked for
    if bold > limit:
        found.append(f"{bold} bold phrases: keep bold to at most {limit}")
    for m in BANNED.finditer(p):
        found.append(f'the word "{m.group(0)}"')
    for m in NOT_X_Y.finditer(p):
        found.append(f'a "not X, it\'s Y" frame: "{m.group(0)[:60]}"')
    leaks = field_name_leaks(text, facts)
    if leaks:
        found.append("data field names in the text (" + ", ".join(leaks[:4]) + "): say them in plain words, never as variable names or in backticks")
    for m in HOOKS.finditer(p):
        found.append(f'a hook or chat ritual: "{m.group(0)}"')
    seen: list[str] = []
    return [x for x in found if not (x in seen or seen.append(x))][:12]


def strip_em_dashes(text: str) -> str:
    """Safety net: dashes used as punctuation (em, en, horizontal bar, "--", &mdash;) become commas, or a space after existing punctuation;
    number ranges get a plain hyphen; code blocks are left alone and lines are never merged."""
    def fix(part: str) -> str:
        part = part.replace("&mdash;", "\u2014").replace("&ndash;", "\u2013")
        part = re.sub(r"(?<=\d)[ \t]*[\u2013\u2212][ \t]*(?=\d)", "-", part)
        part = re.sub(r"(?<=\s)\u2212(?=\d)", "-", part)
        return re.sub(r"([.!?,;:])?[ \t]*(?:[\u2014\u2015]|\u2013|--)[ \t]*", lambda m: (m.group(1) + " ") if m.group(1) else ", ", part)

    return "".join(x if x.startswith("```") else fix(x) for x in re.split(r"(```.*?```)", text, flags=re.S))


FILLER = re.compile(r"\b(quietly|genuinely|truly|deeply|incredibly)\b,?[ \t]*", re.I)


def strip_filler(text: str) -> str:
    """Safety net: the empty intensifiers the style rules ban are removed, and the next word keeps a capital if one started the sentence."""
    def fix(part: str) -> str:
        def drop(m: re.Match) -> str:
            return ""
        out = FILLER.sub(drop, part)
        # "Quietly, they won" -> "they won": restore the sentence-initial capital
        return re.sub(r"(^|[.!?]\s+|\n)([a-z])", lambda m: m.group(1) + m.group(2).upper(), out) if out != part else out

    return "".join(x if x.startswith("```") else fix(x) for x in re.split(r"(```.*?```)", text, flags=re.S))


# --- field names: the data's variable names are for the writer, never for the reader --------------------------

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
    "rank_change": "standings move", "power_change": "power rank move", "streak_plain": "streak", "playoff_status": "playoff status",
    "rank_in_3_years": "rank in three years", "change_in_3_years_pct": "three-year change", "aging_share_pct": "share of the roster past its prime",
}


NAME_KEYED = {"picks_by_team", "trends_by_team", "moves_by_team"}  # dicts whose keys are team names, not field names


def _known_keys(facts: dict | None) -> set[str]:
    keys = set(PLAIN_NAMES)

    def walk(v, parent=""):
        if isinstance(v, dict):
            for k, x in v.items():
                if isinstance(k, str) and "_" in k and parent not in NAME_KEYED:
                    keys.add(k)
                walk(x, k)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x, parent)

    if facts:
        walk(facts)
    return keys


def field_name_leaks(text: str, facts: dict | None = None) -> list[str]:
    """Data field names in the prose: the snake_case keys the facts use, other forms of them (camelCase, SCREAMING_CASE, hyphenated) and
    anything in backticks. A snake_case word that is not one of the keys (a gamer tag like johnny_football) is not a leak."""
    from .guards import key_leaks

    p = prose(text)
    known = _known_keys(facts)
    found = [m.group(0) for m in FIELD_NAME.finditer(p) if m.group(0) in known]
    found += key_leaks(text, facts or {})
    found += [f"`{m.group(1)}`" for m in BACKTICKED.finditer(p)]
    return list(dict.fromkeys(found))[:8]


def humanize_fields(text: str, facts: dict | None = None) -> str:
    """Safety net: any data field name left in the prose, in any shape (snake_case, camelCase, SCREAMING_CASE, hyphenated), becomes plain
    words, and backticks are dropped (tables are untouched)."""
    squash = lambda w: re.sub(r"[^a-z0-9]", "", w.lower())  # noqa: E731
    known = {squash(k): k for k in _known_keys(facts) if len(squash(k)) >= 7}

    def plain(m: re.Match) -> str:
        key = known.get(squash(m.group(0)))
        return PLAIN_NAMES.get(key, key.replace("_", " ")) if key else m.group(0)

    out = []
    for part in re.split(r"(```.*?```)", text, flags=re.S):
        if part.startswith("```"):
            out.append(part)
            continue
        part = BACKTICKED.sub(lambda m: m.group(1), part)
        out.append(re.sub(r"[A-Za-z][A-Za-z0-9_\-]{6,}", plain, part))
    return "".join(out)


# --- repeating earlier posts (see analysis/variety.py) ---------------------------------------------------------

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
    """Where this draft repeats the league's earlier posts: the same opening, or the same long phrases. Needs the history the writer was
    given; without it (or for a report with no variety plan) there is nothing to compare."""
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
    # shared structure like "playoff odds jumped from N to N" is not a copy: count only stretches with enough real words in them
    real = [r for r in runs if sum(w not in REPEAT_FILLER for w in mine[r[0]:r[-1] + min_run]) >= 7]
    if len(real) >= 2 or any(len(r) + min_run - 1 >= 14 for r in real):  # two shared phrases, or one long stretch copied whole
        shown = [" ".join(mine[r[0]:r[-1] + min_run]) for r in real[:2]]
        out.append("it repeats whole phrases from an earlier post (" + "; ".join(f'"{x}"' for x in shown) + "): say them a new way")
    return out
