"""Hard guards for finished posts: things that must never reach Discord, however the writer phrased them.

Each guard answers one rule the owner set: no player values, no hint of whose team is whose or who built the bot, the right
vocabulary for the league's sport and format, no data field names, no links or pings, no invented home field. The same guards
run as checks (so the writer is sent back to fix the post) and as a last resort (the offending sentence is cut out)."""

from __future__ import annotations

import re

from .checks import PLACEHOLDER, _norm, prose, split_sentences

# --- the rules ---------------------------------------------------------------------------------------------

VALUE_PATTERNS = (
    r"\b(?:worth|valued at|value of|roster value|\$ ?value)\b[^.\n]{0,40}?\d",
    r"\d[\d,.]*\s*k?\s+(?:in\s+)?(?:trade\s+|dynasty\s+|roster\s+|player\s+|market\s+)?value\b",
    r"\bvalue\b[^.\n]{0,25}\d{3,}",
    r"\b(?:up|down|gained|lost|rose|fell|dropped|climbed|sank)\s+[+-]?\d{3,}\b[^.\n]{0,30}(?:30 days|this month|last month|value)",
    r"\b(?:trade|dynasty|player|market) values?\b",
)
IDENTITY_PATTERNS = (
    r"[\w.+-]+@[\w-]+\.[\w.-]+",  # an email address
    r"\bmy (?:own )?(?:team|squad|roster|league)\b",
    r"\byour (?:team|squad)\b",
    r"\b(?:bot|app)(?:'s)? (?:creator|owner|developer|author|builder)\b",
    r"\b(?:creator|owner|developer|author|builder) of (?:this|the) (?:bot|app)\b",
    r"\b(?:set|built|made|created|wrote|configured|programmed)\s+(?:up\s+)?(?:this|the) bot\b",
    r"\bwhoever (?:set|built|made|runs|wrote)\b",
    r"\b(?:favou?rite|beloved) team\b",
    r"\bgoing easy on\b",
)
HOME_AWAY = r"\b(?:hosts?|hosting|travell?(?:s|ing)?|on the road|road (?:game|trip)|home[- ]field|at home|home team|away team)\b"
SOURCE_TALK = (
    r"\b(?:according to|per|based on) the (?:data|json|facts|numbers provided)\b",
    r"\bthe (?:data|json|facts|fields?) (?:says?|shows?|has|lists?|gives?|indicates?|suggests?)\b",
    r"\bin the (?:data|json)\b",
    r"\bthe fields?\b",
)
# The writer talking about its own instructions or settings instead of the league ("Not quite throwback since historical flag isn't set").
# Worded narrowly: "his lineup isn't set" and "a flag on the play" are real fantasy and football talk.
META_TALK = (
    r"\b(?:historical|throwback|reminders?) (?:flag|field|setting)\b",
    r"\bflag (?:is|isn't|is not|was|wasn't) (?:set|true|false)\b",
    r"\bstandard header\b",
    r"\b(?:per|following|according to|as per) (?:the|my) (?:instructions?|prompt|system prompt|format instructions?)\b",
    r"\b(?:as instructed|my instructions|the prompt|the system prompt)\b",
    r"^(?:note|skipping|skip)\b\s*[:\-]",
    r"^(?:i'll|i will|i'm going to|let me) (?:skip|write|use|leave|start|add|open|go with|keep|stick)\b",
)
DYNASTY_WORDS = (r"re-?build\w*", r"tank(?:s|ed|ing)?", r"windows?", r"prospects?", r"stash\w*", r"keepers?", r"draft capital", r"dynasty",
                 r"long game", r"long-term", r"building for the future", r"future picks?", r"years ahead", r"years to come", r"next (?:year|season)(?:'s)?")
FOOTBALL_WORDS = (r"QB", r"RB", r"WR", r"TE", r"NFL", r"quarterbacks?", r"running backs?", r"wide receivers?", r"tight ends?", r"FLEX", r"touchdowns?",
                  r"gridiron", r"field goals?", r"kickers?", r"D/ST", r"bye weeks?", r"end zone", r"super ?flex", r"PPR")
BASKETBALL_WORDS = (r"NBA", r"dunks?", r"rebounds?", r"three-pointers?", r"3-pointers?", r"tip-?off", r"hardwood", r"point guards?", r"shooting guards?",
                    r"triple-doubles?", r"double-doubles?", r"free throws?")
BOX_SCORE_WORDS = (r"minutes", r"assists?", r"shooting", r"games this week", r"field-goal", r"shot \d+ percent", r"\d+ percent from", r"dunks?",
                   r"rebounds?", r"three-pointers?", r"3-pointers?", r"double-doubles?", r"triple-doubles?", r"free throws?")


def _team_names(facts: dict) -> list[str]:
    rows = (facts.get("standings") or []) + (facts.get("outlook") or []) + (facts.get("team_cards") or [])
    names = {r["team"].strip() for r in rows if isinstance(r, dict) and r.get("team")}
    names |= {(r.get("owner") or "").strip() for r in rows if isinstance(r, dict) and len(r.get("owner") or "") >= 5}
    return sorted(names, key=len, reverse=True)


def _without_names(sentence: str, names: list[str]) -> str:
    s = _norm(sentence)
    for n in names:
        s = s.replace(_norm(n), " ")
    return s


def _any(patterns, text: str, flags=re.I) -> bool:
    return any(re.search(p, text, flags) for p in patterns)


def sentence_problems(sentence: str, facts: dict, names: list[str]) -> list[str]:
    """Which hard rules this one sentence breaks (empty if none)."""
    league = facts.get("league") or {}
    report, sport, dynasty = facts.get("report"), league.get("sport"), league.get("dynasty")
    s = _without_names(sentence, names)
    out = []
    if _any(META_TALK, s.strip()):
        out.append("talks about the writer's own instructions or settings")
    if report == "personal":  # your private briefing is addressed to you and may talk about values: only the universal rules apply
        if re.search(HOME_AWAY, s, re.I):
            out.append("invents a home field (there is none)")
        if _any(SOURCE_TALK, s):
            out.append("talks about the data itself")
        return out
    if _any(VALUE_PATTERNS, s):
        out.append("states a player or trade value")
    if _any(IDENTITY_PATTERNS, s):
        out.append("hints at whose team is whose, or who built the bot")
    if re.search(HOME_AWAY, s, re.I):
        out.append("invents a home field (there is none)")
    if _any(SOURCE_TALK, s):
        out.append("talks about the data itself")
    if dynasty is False:
        words = DYNASTY_WORDS[:-1] if report == "wrapped" else DYNASTY_WORDS  # the wrapped sign-off may say "next season's draft"
        if _any([r"\b" + w + r"\b" for w in words], s):
            out.append("uses dynasty or rebuilding language in a redraft league")
    if sport == "nba":
        pats = FOOTBALL_WORDS + (BOX_SCORE_WORDS if report in ("recap", "preview", "wrapped") else ())
        if any(re.search(r"\b" + w + r"\b", sentence if w.isupper() and len(w) <= 4 else s, re.I if not (w.isupper() and len(w) <= 4) else 0) for w in pats):
            out.append("uses football words or box-score stats in a basketball post")
    elif sport == "nfl":
        if _any([r"\b" + w + r"\b" for w in BASKETBALL_WORDS], s):
            out.append("uses basketball words in a football post")
    return out


def prose_sentences(text: str) -> list[str]:
    return [x.strip() for line in re.split(r"\n+", prose(text)) for x in split_sentences(line) if x.strip()]


def guard_problems(text: str, facts: dict) -> list[str]:
    """Every sentence that breaks a hard rule, with the rule, for the writer to fix."""
    names = _team_names(facts)
    return [f'"{s[:140]}" ({", ".join(p)})' for s in prose_sentences(text) if (p := sentence_problems(s, facts, names))]


def key_leaks(text: str, facts: dict) -> list[str]:
    """The data's snake_case or camelCase keys written out in any form: win_now_rank, winNowRank, WIN_NOW_RANK, win-now-rank, standings[0].team."""
    keys = set()

    from .checks import NAME_KEYED

    def walk(v, parent=""):
        if isinstance(v, dict):
            for k, x in v.items():
                # camelCase keys start lower-case (winNowRank); "ThugJug" or "BearsFan27" is a team name
                if isinstance(k, str) and parent not in NAME_KEYED and ("_" in k or (re.search(r"[a-z][A-Z]", k) and k[0].islower())):
                    keys.add(re.sub(r"[^a-z0-9]", "", k.lower()))
                walk(x, k)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x, parent)

    walk(facts)
    from .checks import PLAIN_NAMES

    keys |= {re.sub(r"[^a-z0-9]", "", k.lower()) for k in PLAIN_NAMES}
    keys = {k for k in keys if len(k) >= 7}
    p = prose(text)
    found = [m.group(0) for m in re.finditer(r"[A-Za-z][A-Za-z0-9_\-]{6,}", p) if re.sub(r"[^a-z0-9]", "", m.group(0).lower()) in keys]
    found += re.findall(r"\b[a-z_]+\[\d+\](?:\.\w+)?", p)
    return list(dict.fromkeys(found))[:8]


# --- cleanup and last-resort cutting -----------------------------------------------------------------------

def _outside_fences(text: str, fn) -> str:
    parts = re.split(r"(```.*?```)", text, flags=re.S)
    return "".join(x if x.startswith("```") else fn(x) for x in parts)


def sanitize(text: str, max_bold: int = 6) -> str:
    """Strip what can ping, link or phish: mentions, links, invites, emails, unknown placeholders; unwrap a post that came back in
    a code fence; and cap the bold."""
    from .tables import PLACEHOLDERS

    t = text.strip()
    if t.startswith("```") and t.endswith("```") and t.count("```") == 2:
        t = re.sub(r"^```[a-z]*\n?|\n?```$", "", t).strip()

    def clean(part: str) -> str:
        part = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", part)
        part = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", part)
        part = re.sub(r"https?://\S+|www\.\S+|discord(?:app)?\.(?:gg|com/invite)/\S+", "", part, flags=re.I)
        part = re.sub(r"<@[!&]?\d+>|<#\d+>", "", part)
        part = re.sub(r"@(everyone|here)\b", r"\1", part, flags=re.I)
        part = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "", part)
        part = PLACEHOLDER.sub(lambda m: m.group(0) if m.group(0) in PLACEHOLDERS else "", part)
        return part

    t = _outside_fences(t, clean)
    count = 0

    def cap(m: re.Match) -> str:
        nonlocal count
        count += 1
        return m.group(0) if count <= max_bold else m.group(1)

    return _outside_fences(t, lambda part: re.sub(r"\*\*([^*\n]+)\*\*", cap, part))


def cut_sentences(text: str, sentences: list[str]) -> str:
    """Remove the given sentences from the prose (a bullet that empties out goes with them)."""
    for s in sentences:
        # a cut at the start of a line leaves nothing behind (not a stray leading space)
        text = re.sub(r"[ \t]*" + re.escape(s) + r"[ \t]*", lambda m: "" if m.start() == 0 or m.string[m.start() - 1] == "\n" else " ", text, count=1)
    text = re.sub(r"(?m)^[ \t]*(?:[-*]|\d+\.)[ \t]*$\n?", "", text)
    return re.sub(r"[ \t]+\n", "\n", re.sub(r"\n{3,}", "\n\n", text))


def last_resort(text: str, facts: dict) -> str:
    """Cut every sentence that still breaks a hard rule after the writer's retries."""
    names = _team_names(facts)
    bad = [s for s in prose_sentences(text) if sentence_problems(s, facts, names)]
    return cut_sentences(text, bad) if bad else text


def split_long_paragraphs(text: str, limit: int = 380) -> str:
    """Phones show a wall of text for a paragraph this long: break it at sentence boundaries into paragraphs of about half the length
    (bullets, headings, tables and short paragraphs are left alone)."""
    def fix(part: str) -> str:
        out = []
        for para in part.split("\n\n"):
            if len(para) <= limit or "\n" in para.strip("\n") or re.match(r"\s*(?:[-*#>]|\d+\.)", para):
                out.append(para)
                continue
            sentences = split_sentences(para.strip())
            chunk, chunks = "", []
            for sent in sentences:
                if chunk and len(chunk) + len(sent) > limit * 0.62:
                    chunks.append(chunk)
                    chunk = sent
                else:
                    chunk = (chunk + " " + sent).strip()
            chunks.append(chunk)
            out.append("\n\n".join(chunks))
        return "\n\n".join(out)

    return _outside_fences(text, fix)
