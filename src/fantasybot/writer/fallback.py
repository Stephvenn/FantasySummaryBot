"""Plain template used when no LLM is configured or the LLM call fails."""

from __future__ import annotations


def write_draft_fallback(facts: dict) -> str:
    lg, d = facts["league"], facts["draft"]
    lines = [f"# {lg['name']} — {lg['season']} Draft Recap", f"{d['draft_type'].title()} draft, {d['total_picks']} picks"]
    if d.get("first_round"):
        lines.append("\n## First round")
        lines += [f"- {p}" for p in d["first_round"]]
    if d.get("most_expensive"):
        lines.append("\n## Biggest prices")
        lines += [f"- {p}" for p in d["most_expensive"]]
    lines.append("\n## Teams")
    for team, t in d["picks_by_team"].items():
        lines.append(f"**{team}**: " + ", ".join(t["picks"][:5]) + (" …" if len(t["picks"]) > 5 else ""))
    return "\n".join(lines)


def write_fallback(facts: dict) -> str:
    if facts["report"] == "draft":
        return write_draft_fallback(facts)
    lg = facts["league"]
    lines = [f"# {lg['name']} — Week {lg['week']} {'Recap' if facts['report'] == 'recap' else 'Preview'}"]

    if facts.get("games"):
        lines.append("\n## Results")
        for g in facts["games"]:
            if "bye" in g:
                lines.append(f"- {g['bye']}: bye")
                continue
            h, a = g["home"], g["away"]
            lines.append(f"- {h['team']} {h['score']} vs {a['team']} {a['score']}")

    aw = facts.get("awards") or {}
    if aw:
        lines.append("\n## Awards")
        if "high_score" in aw:
            lines.append(f"- High score: {aw['high_score']['team']} ({aw['high_score']['score']})")
        if "low_score" in aw:
            lines.append(f"- Low score: {aw['low_score']['team']} ({aw['low_score']['score']})")
        if "closest_game" in aw:
            c = aw["closest_game"]
            lines.append(f"- Closest game: {c['winner']} over {c['loser']} by {c['margin']}")
        if "biggest_blowout" in aw:
            b = aw["biggest_blowout"]
            lines.append(f"- Blowout: {b['winner']} over {b['loser']} by {b['margin']}")
        if aw.get("player_of_the_week"):
            p = aw["player_of_the_week"]
            lines.append(f"- Player of the week: {p['player']} ({p['points']}) for {p['team']}")

    if facts.get("matchups"):
        lines.append("\n## Matchups")
        for g in facts["matchups"]:
            h, a = g["home"], g["away"]
            lines.append(f"- {h['team']} ({h['record']}) vs {a['team']} ({a['record']})")

    if facts.get("transactions") or facts.get("recent_transactions"):
        lines.append("\n## Transactions")
        lines += [f"- {t}" for t in facts.get("transactions") or facts.get("recent_transactions")]

    if facts.get("injured_starters"):
        lines.append("\n## Injured starters")
        lines += [f"- {i['player']} ({i['status']}) — {i['team']}" for i in facts["injured_starters"]]

    lines.append("\n## Standings")
    lines += [f"{s['rank']}. {s['team']} {s['record']} ({s['points_for']} PF)" for s in facts["standings"]]

    if facts.get("playoff_odds"):
        lines.append("\n## Playoff odds")
        lines += [f"- {p['team']}: {p['playoff_pct']}%" for p in facts["playoff_odds"]]

    if facts.get("reminders"):
        lines.append("\n## Reminders")
        lines += [f"- {r}" for r in facts["reminders"]]
    return "\n".join(lines)
