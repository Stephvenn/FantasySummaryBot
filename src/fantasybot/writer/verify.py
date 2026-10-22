"""A second AI pass that reviews a finished post against the data and makes the small corrections itself.

The writer is good at tone and sometimes invents small things: a reason, a bye week, a streak. A separate call, with a
different job (check and edit, don't write), reads the post next to the facts and fixes or removes only what the data doesn't
support, leaving everything else exactly as written."""

from __future__ import annotations

import json
import re

PLACEHOLDER = re.compile(r"\{\{[A-Z_]+\}\}")
SEPARATOR = "===POST==="

REVIEWER_SYSTEM = f"""You are a strict fact-checking editor for a fantasy sports league's Discord post. You get the league data as JSON and a draft post.
Find every statement the data does NOT support, and fix it with the smallest possible edit:
- invented events, plays, quotes, news, injuries, reasons or causes ("because he was resting", "after a bye", "the coach benched him")
- backstory, rivalries, trends over several weeks, or comparisons with past weeks or seasons that are not in the data (the `history` section counts as data)
- a wrong number, record, streak, rank, projection, percentage, score margin, or the wrong team or player attached to a fact
- an outcome described the wrong way round (who won, who lost, who is ahead)
- a data field name or variable name written out (snake_case words like avg_score, anything in backticks): rewrite it in plain words
Supported means stated in the data, or a direct calculation or comparison from it (a margin, a sum, "the highest score", "ranked 3rd").
Opinions, analysis, interpretation of the numbers, jokes, trash talk and predictions are fine as long as they don't assert an unsupported fact.
Be precise, not nitpicky: leave anything you can verify from the data alone. If the data simply lacks a field (a missing position, an absent price), the data cannot contradict the sentence: leave that sentence alone and never "correct" it from a partial count. Never add facts.
How to edit: remove the unsupported clause or sentence, or correct the number or name using the data. Do not rewrite anything else: keep every other word,
the headings, their order, the {{{{PLACEHOLDER}}}} lines and the code-block tables exactly as they are. Never add new claims.
Output exactly NO_CHANGES if the draft is fully supported. Otherwise output exactly this, with nothing before or after:
CHANGES:
- <one short line per change: what was wrong and what you did>
{SEPARATOR}
<the complete corrected post>"""


def build_review_request(facts: dict, text: str) -> tuple[str, str]:
    return REVIEWER_SYSTEM, "League data (JSON):\n" + json.dumps(facts) + "\n\nDraft post:\n" + text


def parse_review(raw: str, original: str) -> tuple[list[str], str | None]:
    """(changes made, corrected post), or ([], None) when nothing changed or the edit can't be trusted.

    An edit is rejected if it drops a table placeholder or a section heading, or shrinks the post by more than a third:
    the reviewer is only allowed to make small corrections."""
    if SEPARATOR not in raw or raw.strip().startswith("NO_CHANGES"):
        return [], None
    head, post = raw.split(SEPARATOR, 1)
    post = post.strip()
    changes = [line.lstrip("- ").strip() for line in head.splitlines() if line.strip().startswith("-")]
    headings = lambda t: re.findall(r"^#{1,3} .+$", t, re.M)  # noqa: E731
    if (not post or set(PLACEHOLDER.findall(post)) != set(PLACEHOLDER.findall(original)) or len(headings(post)) < len(headings(original))
            or len(post) < 0.67 * len(original) or len(post) > 1.1 * len(original)):
        return [], None
    return changes, post
