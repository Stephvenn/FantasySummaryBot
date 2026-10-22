"""Monospace tables for Discord.

Discord doesn't render markdown tables, so tables are code blocks. They're built
here from the facts (exact numbers, perfect alignment) and dropped into the
written post wherever the writer put a placeholder like {{STANDINGS_TABLE}}.
Kept ~42 characters wide so they fit on a phone without wrapping.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Callable

NAME_WIDTH = 12


def _width(text: str) -> int:
    """Display width: emoji and CJK characters take two columns in a monospace block."""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" or ord(c) >= 0x1F000 else 0 if unicodedata.combining(c) or c in "\u200d\ufe0f" else 1 for c in text)


def _fit(team: str, width: int = NAME_WIDTH) -> str:
    """The team name cut to `width` display columns (with an ellipsis), and with nothing that could break out of the code block."""
    team = team.replace("`", "'").replace("\n", " ").strip()
    if _width(team) <= width:
        return team
    out = ""
    for c in team:
        if _width(out + c) > width - 1:
            break
        out += c
    return out + "…"


def _name(team: str) -> str:
    fitted = _fit(team)
    return fitted + " " * (NAME_WIDTH - _width(fitted))


def _move(change: int | None) -> str:
    if not change:
        return " "
    return ("▲" if change > 0 else "▼") + str(abs(change))


def _block(lines: list[str]) -> str:
    return "```\n" + "\n".join(lines) + "\n```" if lines else ""


STATUS_MARK = {"clinched_top_seed": " ✓1", "clinched": " ✓", "eliminated": " ✗"}


def _odds(r: dict) -> str:
    """Playoff odds for the table: the clinch mark instead of a percentage once it's settled, and never a rounded-up certainty."""
    mark = STATUS_MARK.get(r.get("playoff_status"))
    if mark:
        return mark.strip().rjust(5)
    pct = r.get("playoff_pct", 0) or 0
    if 99.5 <= pct < 100:
        return ">99%".rjust(5)
    if 0 < pct < 0.5:
        return "<1%".rjust(5)
    return f"{pct:.0f}%".rjust(5)


def standings_table(facts: dict) -> str:
    rows = facts.get("standings") or []
    with_odds = any("playoff_pct" in r for r in rows)
    lines = [" # Team         Rec      PF Pwr" + ("   Odds" if with_odds else "")]
    for r in rows:
        line = f"{r['rank']:>2} {_name(r['team'])} {r['record']:>5} {r['points_for']:>7.1f} {r.get('power_rank') or '':>2}{_move(r.get('power_change')):<3}"
        if with_odds:
            line += _odds(r)
        elif STATUS_MARK.get(r.get("playoff_status")):
            line += STATUS_MARK[r["playoff_status"]]
        lines.append(line.rstrip())
    return _block(lines) if rows else ""


def scoreboard_table(facts: dict) -> str:
    lines = []
    for g in facts.get("games") or []:
        if "bye" in g or "winner" not in g:
            continue
        h, a = g["home"], g["away"]
        w, l = (h, a) if h["score"] >= a["score"] else (a, h)
        lines.append(f"{_name(w['team'])} {w['score']:>6.1f} - {l['score']:<6.1f} {_fit(l['team'])}")
    return _block(lines)


def matchups_table(facts: dict) -> str:
    lines = []
    for g in facts.get("matchups") or facts.get("next_week_matchups") or []:
        h, a = g["home"], g["away"]
        lines.append(f"{_name(h['team'])} {h['record']:>5}  vs  {a['record']:<5} {_fit(a['team'])}")
    return _block(lines)


def dynasty_table(facts: dict) -> str:
    rows = facts.get("outlook") or []
    lines = [" # Team         Fut Now  Age Picks"]
    for r in rows:
        age = f"{r['avg_age']:.1f}" if r.get("avg_age") else "  - "
        picks = f"{r.get('pick_count', 0)}"
        lines.append(f"{r['future_rank']:>2} {_name(r['team'])} {r['future_score']:>3} #{r['win_now_rank']:<2} {age:>4} {picks:>4}  {r['window'].split()[0]}")
    return _block(lines) if rows else ""


def luck_table(facts: dict) -> str:
    """Luck bars and strength of schedule for every team. Past / Next: how tough the schedule already faced and still to
    face is, ranked among the league (1 = toughest)."""
    rows = (facts.get("schedule_luck") or {}).get("teams") or []
    lines = ["Team         Rec  Luck   Bar     Past Next"]
    for r in rows:
        n = min(3, round(abs(r["luck"]) * 2))
        bar = ("░" * n).rjust(3) + "|" + ("█" * n if r["luck"] > 0 else "").ljust(3) if r["luck"] < 0 else "   |" + ("█" * n).ljust(3)
        lines.append(f"{_name(r['team'])} {r['record']:>4} {r['luck']:>+5.1f} {bar} {r.get('faced_rank') or '':>4} {r.get('ahead_rank') or '':>4}".rstrip())
    return _block(lines) if rows else ""


PLACEHOLDERS: dict[str, Callable[[dict], str]] = {
    "{{LUCK_TABLE}}": luck_table,
    "{{STANDINGS_TABLE}}": standings_table,
    "{{SCOREBOARD_TABLE}}": scoreboard_table,
    "{{MATCHUPS_TABLE}}": matchups_table,
    "{{DYNASTY_TABLE}}": dynasty_table,
}


def render_tables(text: str, facts: dict) -> str:
    """Swap placeholders for real tables; a report's main table is added even if the writer forgot it."""
    main = "{{DYNASTY_TABLE}}" if facts.get("report") == "dynasty" else "{{STANDINGS_TABLE}}"
    heading = "## 🔮 Dynasty Outlook" if facts.get("report") == "dynasty" else "## 📊 Standings"
    for token, build in PLACEHOLDERS.items():
        table = build(facts) if token in text or token == main else ""
        if token in text:
            text = text.replace(token, table)
        elif token == main and table:
            text = text.rstrip() + f"\n\n{heading}\n" + table
    return re.sub(r"\{\{[A-Z_]+\}\}", "", text)  # a placeholder nothing fills (the writer invented one) never reaches Discord
