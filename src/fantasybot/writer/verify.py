"""A second AI pass that checks a finished post against the data and returns the small corrections as exact edits."""

from __future__ import annotations

import json
import re

from .checks import PLACEHOLDER, without_old_posts

SEPARATOR = "===EDITS==="
EDIT = re.compile(r"^<<<<\n(.*?)\n====\n(.*?)^>>>>[ \t]*$", re.M | re.S)

REVIEWER_SYSTEM = f"""You are a strict fact-checking editor for a fantasy sports league's Discord post. You get the league data as JSON and a draft post.
Find every statement the data does NOT support, and fix it with the smallest possible edit:
- invented events, plays, quotes, news, injuries, reasons or causes ("because he was resting", "after a bye", "the coach benched him")
- backstory, rivalries, trends over several weeks, or comparisons with past weeks or seasons that are not in the data (the `history` section counts as data)
- a wrong number, record, streak, rank, projection, percentage, score margin, or the wrong team or player attached to a fact
- an outcome described the wrong way round (who won, who lost, who is ahead)
- a data field name or variable name written out (snake_case words like avg_score, anything in backticks): rewrite it in plain words
Supported means stated in the data, or a direct calculation or comparison from it (a margin, a sum, "the highest score", "ranked 3rd").
Opinions, analysis, interpretation of the numbers, jokes, trash talk and predictions are fine as long as they don't assert an unsupported fact.
Hunches and bold calls (momentum, a gut feeling, a dark horse to win it all) are opinions: leave them. `history.notebook` is the bot's own notes from its earlier posts: a callback to something in it (a running joke, an earlier pick) is fine, but it is never evidence for a number or a result.
Be precise, not nitpicky: leave anything you can verify from the data alone. If the data simply lacks a field (a missing position, an absent price), the data cannot contradict the sentence: leave that sentence alone and never "correct" it from a partial count. Never add facts.
An automatic checker may also list problems it found in the draft. Fix every one of them the same way, keeping the post's voice.
How to edit: remove the unsupported clause or sentence, or correct the number or name using the data. Change nothing else: never touch
the headings or the {{{{PLACEHOLDER}}}} lines, and never add new claims.
Output exactly NO_CHANGES if the draft needs no change. Otherwise output exactly this, with nothing before or after:
CHANGES:
- <one short line per change: what was wrong and what you did>
{SEPARATOR}
<<<<
<text copied exactly from the draft, character for character: the whole sentence or clause, long enough to appear only once>
====
<what replaces it; nothing at all to delete it>
>>>>
<one such block per edit>"""


def build_review_request(facts: dict, text: str, problems: str = "") -> tuple[str, str]:
    ask = "League data (JSON):\n" + json.dumps(without_old_posts(facts)) + "\n\nDraft post:\n" + text
    if problems:
        ask += "\n\nThe automatic checker found these problems in the draft. Fix every one with an edit:" + problems
    return REVIEWER_SYSTEM, ask


def apply_edits(text: str, edits: list[tuple[str, str]]) -> tuple[str, int]:
    """Each edit whose old text appears exactly once is applied; a deletion takes one neighbouring space with it."""
    applied = 0
    for old, new in edits:
        if not old.strip() or text.count(old) != 1:
            continue
        i = text.index(old)
        j = i + len(old)
        if not new:
            if text[j:j + 1] == " ":
                j += 1
            elif text[i - 1:i] == " ":
                i -= 1
        text, applied = text[:i] + new + text[j:], applied + 1
    return text, applied


def parse_review(raw: str, original: str) -> tuple[list[str], str | None]:
    """(changes made, corrected post), or ([], None) when nothing changed or the edit can't be trusted."""
    if SEPARATOR not in raw or raw.strip().startswith("NO_CHANGES"):
        return [], None
    head, body = raw.split(SEPARATOR, 1)
    post, applied = apply_edits(original, [(m.group(1), m.group(2).removesuffix("\n")) for m in EDIT.finditer(body)])
    changes = [line.lstrip("- ").strip() for line in head.splitlines() if line.strip().startswith("-")]
    headings = lambda t: re.findall(r"^#{1,3} .+$", t, re.M)  # noqa: E731
    if (not applied or not post.strip() or set(PLACEHOLDER.findall(post)) != set(PLACEHOLDER.findall(original))
            or len(headings(post)) < len(headings(original)) or len(post) < 0.67 * len(original) or len(post) > 1.1 * len(original)):
        return [], None
    return changes, post.strip()
