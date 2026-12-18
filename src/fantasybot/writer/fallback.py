"""Plain template used when no LLM is configured or the LLM call fails."""

from __future__ import annotations

from typing import Iterable


def _section(lines: list[str], title: str, items: Iterable[str], bullet: str = "- ") -> None:
    items = list(items)
    if items:
        lines.append(f"\n## {title}")
        lines += [f"{bullet}{i}" for i in items]


def _label(key: str) -> str:
    """A data key as a readable label: 'mvp' -> 'MVP', 'best_single_game' -> 'Best single game'."""
    return "MVP" if key == "mvp" else key.replace("_", " ").capitalize()


def _award_lines(aw: dict) -> list[str]:
    fmt = {
        "high_score": lambda a: f"High score: {a['team']} ({a['score']})",
        "low_score": lambda a: f"Low score: {a['team']} ({a['score']})",
        "closest_game": lambda a: f"Closest game: {a['winner']} over {a['loser']} by {a['margin']}",
        "biggest_blowout": lambda a: f"Blowout: {a['winner']} over {a['loser']} by {a['margin']}",
        "player_of_the_week": lambda a: f"Player of the week: {a['player']} ({a['points']}) for {a['team']}",
    }
    return [f(aw[k]) for k, f in fmt.items() if aw.get(k)]


def _pickem_lines(pk: dict | None) -> list[str]:
    if not pk or not pk.get("champion"):
        return []
    champ, chalk = pk["champion"], pk["chalk"]
    lines = [f"Champion: {champ['team']} (${champ['bankroll']})",
             f"The chalk finished with ${chalk['bankroll']}, ahead of {len(chalk['players_the_chalk_beat'])} of {len(pk['final_bankrolls'])} players"]
    lines += [f"{label} week: {w['team']} in week {w['week']} ({w['net']:+})" for label, w in (("Best", pk.get("best_week")), ("Worst", pk.get("worst_week"))) if w]
    return lines


def write_fallback(facts: dict) -> str:
    lg = facts["league"]
    if facts["report"] == "draft":
        d = facts["draft"]
        lines = [f"# {lg['name']}: {lg['season']} Draft Recap", f"{d['draft_type'].title()} draft, {d['total_picks']} picks"]
        _section(lines, "First round", d.get("first_round") or [])
        _section(lines, "Biggest prices", d.get("most_expensive") or [])
        _section(
            lines,
            "Teams",
            (f"**{team}**: " + ", ".join(t["picks"][:5]) + (" …" if len(t["picks"]) > 5 else "") for team, t in d["picks_by_team"].items()),
            bullet="",
        )
        return "\n".join(lines)

    if facts["report"] == "dynasty":
        notes = facts.get("league_notes") or {}
        lines = [f"# {lg['name']}: Dynasty Outlook", "{{DYNASTY_TABLE}}"]
        _section(lines, "Top young players", notes.get("top_young_players") or [])
        _section(lines, "Trending up (30 days)", notes.get("risers_30d") or [])
        _section(lines, "Trending down (30 days)", notes.get("fallers_30d") or [])
        _section(lines, "Most draft capital", notes.get("most_draft_capital") or [])
        return "\n".join(lines)

    if facts["report"] == "personal":
        lc = facts.get("lineup_check") or {}
        lines = [f"# 📋 {facts['you']}: Week {lg['week']} Briefing"]
        _section(lines, "Lineup", [*lc.get("starters_not_playing", []), *(f"Start {s['start']} over {s['instead_of']} ({s['why']})" for s in lc.get("suggested_swaps", []))]
                 + ([f"{lc['empty_starting_spots']} empty starting spot(s)"] if lc.get("empty_starting_spots") else []))
        _section(lines, "Waiver targets", (f"{w['player']}" + (f" (bid ${w['bid']})" if w.get("bid") else "") for w in facts.get("waiver_targets") or []))
        _section(lines, "Buy low", (f"{b['player']} from {b['team']} ({b['trend_30d']} in 30 days)" for b in facts.get("buy_low_targets") or []))
        _section(lines, "Watchlist", (f"{w['player']}: {w.get('value', '?')} ({w.get('team', '')})" for w in facts.get("watchlist") or []))
        return "\n".join(lines)

    if facts["report"] == "wrapped":
        champ = lg.get("champion")
        lines = [f"# {lg['name']}: {lg['season']} Wrapped", f"🏆 Champion: **{champ}**" if champ else "",
                 f"🚽 Last place: **{lg['last_place']}**" if lg.get("last_place") else "", "{{STANDINGS_TABLE}}"]
        _section(lines, "Season highlights", (f"{_label(k)}: {v}" for k, v in (facts.get("season_highlights") or {}).items()))
        _section(lines, "Player awards", (f"{_label(k)}: {v}" for k, v in (facts.get("player_awards") or {}).items()))
        _section(lines, "Luck", (f"{r['team']}: {r['luck']:+} wins vs expected" for r in (facts.get("luck") or [])[:1] + (facts.get("luck") or [])[-1:]))
        _section(lines, "Trades in hindsight", (f"Week {t['week']}: " + " / ".join(f"{s['team']} {s['points_started_since']}" for s in t["sides"]) for t in facts.get("trades") or [] if any(s.get("points_started_since") for s in t["sides"])))
        _section(lines, "Best pickups", (f"{a['player']} ({a['team']}): {a['points_started']}" for a in (facts.get("waivers") or {}).get("best_adds") or []))
        ledger = facts.get("all_time_rivalries") or {}
        _section(lines, "All-time rivalries", [f"{r['record']}, last met {r['last_meeting']['result']} ({r['last_meeting']['season']} week {r['last_meeting']['week']})"
                                               for r in ledger.get("most_played") or []][:3])
        _section(lines, "Pick'em", _pickem_lines(facts.get("pickem_season")))
        _section(lines, "Callouts", (f"Week {c['week']}: {c['from']} on {c['to']}: \"{c['claim']}\"" for c in (facts.get("callout_record") or {}).get("claims") or []))
        return "\n".join(x for x in lines if x)

    if facts["report"] == "gameday":
        lines = [f"# ⏱️ {facts['day']['name']} Check-In", "\n## 📍 Where It Stands", "{{GAMEDAY_TABLE}}"]
        _section(lines, "🚨 Lineup Alarms", (f"{t['team']}: {a}" for m in facts.get("matchups") or [] for t in m["teams"] for a in t.get("lineup_alarms") or []))
        lines += ["\n## 🏆 Title Odds", "{{ODDS_TABLE}}", "\n## 🗺️ Bracket", "{{BRACKET_TABLE}}"]
        return "\n".join(lines)

    lines = [f"# {lg['name']}: Week {lg['week']} {facts['report'].title()}"]
    if lg.get("historical"):
        lines.append(f"📼 Throwback: Week {lg['week']}")
    _section(lines, "🚨 Playoff Alerts", facts.get("playoff_alerts") or [])
    if facts.get("games"):
        lines += ["\n## Results", "{{SCOREBOARD_TABLE}}"]
    _section(lines, "Awards", _award_lines(facts.get("awards") or {}))
    if facts.get("matchups"):
        lines += ["\n## Matchups", "{{MATCHUPS_TABLE}}"]
    _section(lines, "Transactions", facts.get("transactions") or facts.get("recent_transactions") or [])
    _section(lines, "Injured starters", (f"{i['player']} ({str(i['status']).replace('_', ' ').lower()}), {i['team']}" for i in facts.get("injured_starters") or []))
    lines += ["\n## Standings", "{{STANDINGS_TABLE}}"]
    _section(lines, "Reminders", facts.get("reminders") or [])
    return "\n".join(lines)
