"""Forgiving name lookup shared by the trade and draft tools: "jsn", "gibbs", "2027 1st"."""

from __future__ import annotations

import difflib
import re
from typing import Callable, Iterable, TypeVar

T = TypeVar("T")


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}


def player_key(name: str) -> str:
    """The same player under any source's spelling: "Marvin Harrison Jr." == "Marvin Harrison Jr"."""
    return "".join(w for w in re.sub(r"[^a-z0-9 ]", "", name.lower()).split() if w not in SUFFIXES)


def match(query: str, items: Iterable[T], label: Callable[[T], str], initials: bool = True) -> list[T]:
    """Items whose label contains the query; else whose initials equal it; else the closest spelling."""
    q = norm(query)
    if not q:
        return []
    items = list(items)
    labels = [(norm(label(x)), x) for x in items]
    hits = [x for k, x in labels if q in k]
    if not hits and initials:
        hits = [x for x in items if norm("".join(w[0] for w in re.findall(r"[A-Za-z0-9]+", label(x)))) == q]
    if not hits:
        close = difflib.get_close_matches(q, [k for k, _ in labels], n=1, cutoff=0.6)
        hits = [x for k, x in labels if close and k == close[0]]
    return hits
