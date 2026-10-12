"""Monospace tables for Discord.

Discord doesn't render markdown tables, so tables are code blocks. They're built
here from the facts (exact numbers, perfect alignment) and dropped into the
written post wherever the writer put a placeholder like {{STANDINGS_TABLE}}.
Kept ~42 characters wide so they fit on a phone without wrapping.
"""

from __future__ import annotations

from typing import Callable

NAME_WIDTH = 12


def _name(team: str) -> str:
    return (team if len(team) <= NAME_WIDTH else team[: NAME_WIDTH - 1] + "…").ljust(NAME_WIDTH)


def _move(change: int | None) -> str:
    if not change:
        return " "
    return ("▲" if change > 0 else "▼") + str(abs(change))


def _block(lines: list[str]) -> str:
    return "```\n" + "\n".join(lines) + "\n```" if lines else ""


def standings_table(facts: dict) -> str:
    rows = facts.get("standings") or []
    with_odds = any("playoff_pct" in r for r in rows)
    lines = [" # Team         Rec      PF Pwr" + ("   Odds" if with_odds else "")]
    for r in rows:
        line = f"{r['rank']:>2} {_name(r['team'])} {r['record']:>5} {r['points_for']:>7.1f} {r.get('power_rank') or '':>2}{_move(r.get('power_change')):<3}"
        if with_odds:
            line += f"{r.get('playoff_pct', 0):>5.0f}%"
        lines.append(line.rstrip())
    return _block(lines) if rows else ""


def scoreboard_table(facts: dict) -> str:
    lines = []
    for g in facts.get("games") or []:
        if "bye" in g or "winner" not in g:
            continue
        h, a = g["home"], g["away"]
        w, l = (h, a) if h["score"] >= a["score"] else (a, h)
        lines.append(f"{_name(w['team'])} {w['score']:>6.1f} - {l['score']:<6.1f} {l['team'][:NAME_WIDTH]}")
    return _block(lines)


def matchups_table(facts: dict) -> str:
    lines = []
    for g in facts.get("matchups") or facts.get("next_week_matchups") or []:
        h, a = g["home"], g["away"]
        lines.append(f"{_name(h['team'])} {h['record']:>5}  vs  {a['record']:<5} {a['team'][:NAME_WIDTH]}")
    return _block(lines)


PLACEHOLDERS: dict[str, Callable[[dict], str]] = {
    "{{STANDINGS_TABLE}}": standings_table,
    "{{SCOREBOARD_TABLE}}": scoreboard_table,
    "{{MATCHUPS_TABLE}}": matchups_table,
}


def render_tables(text: str, facts: dict) -> str:
    """Swap placeholders for real tables. The standings table is always included."""
    for token, build in PLACEHOLDERS.items():
        table = build(facts) if token in text or token == "{{STANDINGS_TABLE}}" else ""
        if token in text:
            text = text.replace(token, table)
        elif token == "{{STANDINGS_TABLE}}" and table:
            text = text.rstrip() + "\n\n## 📊 Standings\n" + table
    return text
