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
