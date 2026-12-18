"""What the league reacted to: which sections of the last recap drew emoji reactions and which drew none."""

from __future__ import annotations

import re

MIN_LIKED = 2
MIN_TOTAL_TO_RATE_IGNORED = 3
NOTE = ("Reactions the league left on last week's recap, by section. A nudge only: keep a liked section if it fits this week, "
        "and cut or freshen an ignored one. Never mention reactions or counts.")


def headings(chunk: str) -> list[str]:
    return [line[3:].strip() for line in chunk.splitlines() if line.startswith("## ")]


def norm(heading: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", heading.lower()).split())


def matches(heading: str, found: list[str]) -> bool:
    """Whether a heading is one of the found ones, ignoring emoji and case (the writer may reword a heading a little)."""
    a = norm(heading)
    return bool(a) and any(a in norm(f) or norm(f) in a for f in found if norm(f))


def signal(chunks: list[str], counts: list[int]) -> dict | None:
    """The liked and ignored sections of a post sent as `chunks` with `counts` reactions each, or None when nothing was reacted to."""
    total = sum(counts)
    if not total:
        return None
    score: dict[str, float] = {}
    current = ""
    for chunk, n in zip(chunks, counts, strict=True):
        found = ([current] if current and not chunk.startswith("## ") else []) + headings(chunk)
        for h in found:
            score[h] = score.get(h, 0) + n / len(found)
        current = (headings(chunk) or [current])[-1]
    if not score:
        return None
    mean = sum(score.values()) / len(score)
    liked = [h for h, s in score.items() if s >= max(MIN_LIKED, mean)]
    ignored = [h for h, s in score.items() if s == 0] if total >= MIN_TOTAL_TO_RATE_IGNORED else []
    return {"note": NOTE, "liked": liked, "ignored": ignored} if liked or ignored else None
