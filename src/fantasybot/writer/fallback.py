"""Plain template used when no LLM is configured or the LLM call fails."""

from __future__ import annotations

from typing import Iterable


def _section(lines: list[str], title: str, items: Iterable[str], bullet: str = "- ") -> None:
    items = list(items)
    if items:
        lines.append(f"\n## {title}")
        lines += [f"{bullet}{i}" for i in items]


def _award_lines(aw: dict) -> list[str]:
    fmt = {
        "high_score": lambda a: f"High score: {a['team']} ({a['score']})",
        "low_score": lambda a: f"Low score: {a['team']} ({a['score']})",
        "closest_game": lambda a: f"Closest game: {a['winner']} over {a['loser']} by {a['margin']}",
        "biggest_blowout": lambda a: f"Blowout: {a['winner']} over {a['loser']} by {a['margin']}",
        "player_of_the_week": lambda a: f"Player of the week: {a['player']} ({a['points']}) for {a['team']}",
    }
    return [f(aw[k]) for k, f in fmt.items() if aw.get(k)]


def write_fallback(facts: dict) -> str:
    lg = facts["league"]
    if facts["report"] == "draft":
        d = facts["draft"]
        lines = [f"# {lg['name']} — {lg['season']} Draft Recap", f"{d['draft_type'].title()} draft, {d['total_picks']} picks"]
        _section(lines, "First round", d.get("first_round") or [])
        _section(lines, "Biggest prices", d.get("most_expensive") or [])
        _section(
            lines,
            "Teams",
            (f"**{team}**: " + ", ".join(t["picks"][:5]) + (" …" if len(t["picks"]) > 5 else "") for team, t in d["picks_by_team"].items()),
            bullet="",
        )
        return "\n".join(lines)

    lines = [f"# {lg['name']} — Week {lg['week']} {facts['report'].title()}"]
    if facts.get("games"):
        lines += ["\n## Results", "{{SCOREBOARD_TABLE}}"]
    _section(lines, "Awards", _award_lines(facts.get("awards") or {}))
    if facts.get("matchups"):
        lines += ["\n## Matchups", "{{MATCHUPS_TABLE}}"]
    _section(lines, "Transactions", facts.get("transactions") or facts.get("recent_transactions") or [])
    _section(lines, "Injured starters", (f"{i['player']} ({i['status']}) — {i['team']}" for i in facts.get("injured_starters") or []))
    lines += ["\n## Standings", "{{STANDINGS_TABLE}}"]  # filled in by tables.render_tables
    _section(lines, "Reminders", facts.get("reminders") or [])
    return "\n".join(lines)
