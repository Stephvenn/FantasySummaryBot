"""A second AI pass that fact-checks a finished post against the data and says what it can't back up.

The writer is good at tone and sometimes invents small things: a reason, a bye week, a streak. A separate call, with a
different job (check, don't write), reads the post next to the facts and lists every statement the data doesn't support.
The post is then rewritten without them; anything still unsupported after that is cut out."""

from __future__ import annotations

import json
import re

VERIFIER_SYSTEM = """You are a strict fact-checker for a fantasy sports league's Discord post. You get the league data as JSON and a draft post.
List every statement in the draft that states something the data does NOT support. Check each of these:
- invented events, plays, quotes, news, injuries, reasons or causes ("because he was resting", "after a bye", "the coach benched him")
- backstory, rivalries, trends over several weeks, or comparisons with past weeks or seasons that are not in the data (the `history` section counts as data)
- a wrong number, record, streak, rank, projection, percentage, score margin, or the wrong team or player attached to a fact
- an outcome described the wrong way round (who won, who lost, who is ahead)
Supported means stated in the data, or a direct calculation or comparison from it (a margin, a sum, "the highest score", "ranked 3rd").
Opinions, jokes, trash talk and predictions are fine as long as they don't assert an unsupported fact. Ignore {{PLACEHOLDER}} lines and code-block tables.
Be precise, not nitpicky: do not flag a statement you can verify from the data.
Output ONLY a JSON array of objects {"quote": "<exact text copied from the draft>", "problem": "<one short reason>"}. Output [] if everything is supported."""


def build_verifier_request(facts: dict, text: str) -> tuple[str, str]:
    return VERIFIER_SYSTEM, "League data (JSON):\n" + json.dumps(facts) + "\n\nDraft post:\n" + text


def parse_issues(raw: str) -> list[dict]:
    """The checker's JSON array, tolerant of text around it; anything unreadable counts as no issues."""
    start, end = raw.find("["), raw.rfind("]")
    if start < 0 or end < start:
        return []
    try:
        items = json.loads(raw[start:end + 1])
    except ValueError:
        return []
    return [{"quote": str(i["quote"]).strip(), "problem": str(i.get("problem", "")).strip()}
            for i in items if isinstance(i, dict) and str(i.get("quote", "")).strip()][:8]


def cut_unsupported(text: str, issues: list[dict]) -> str:
    """Last resort: remove the sentence containing each flagged quote (and any bullet it leaves empty)."""
    for issue in issues:
        quote = re.sub(r"\s+", " ", issue["quote"]).strip(" .")
        flat = re.sub(r"[ \t]+", " ", text)
        i = flat.find(quote)
        if i < 0 or not quote:
            continue
        text = flat
        start = max(text.rfind(". ", 0, i) + 2, text.rfind("\n", 0, i) + 1, 0)
        ends = [e for e in (text.find(". ", i + len(quote)), text.find("\n", i + len(quote))) if e >= 0]
        end = min(ends) if ends else len(text)
        if end < len(text) and text[end] == ".":
            end += 1  # the sentence's own full stop
        whole_line = (start == 0 or text[start - 1] == "\n") and (end >= len(text) or text[end] == "\n")
        text = text[:start] + text[end + 1 if whole_line else end:].lstrip(" ") if whole_line or end >= len(text) else text[:start] + text[end:].lstrip(" ")
    return text
