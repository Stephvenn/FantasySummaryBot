"""board.json: what the Discord commands show for one league, rebuilt after every save."""

from __future__ import annotations

from .pickem import START, STAKE
from .writer.tables import losers_table, odds_table, bracket_table


def _lines(preview: dict) -> list[dict]:
    if preview.get("pickem"):
        return [{"sides": [{k: s[k] for k in ("team", "line", "pct")} for s in p["sides"]]} for p in preview["pickem"]["polls"]]
    return [{"sides": [{"team": g[k]["team"].strip(), "line": g["odds"]["moneyline"][g[k]["team"].strip()],
                        "pct": float(g["odds"]["win_pct"][g[k]["team"].strip()].rstrip("%"))} for k in ("home", "away")],
             "spread": g["odds"]["spread"], "over_under": g["odds"]["over_under"], "favorite": g["odds"]["favorite"]}
            for g in preview["facts"].get("matchups") or [] if g.get("odds")]


def build(records: list[dict], players: dict[str, str]) -> dict | None:
    """What the Discord commands show for one league: this week's lines, the open polls and everyone's bankroll."""
    weekly = [r for r in records if r["report"] in ("recap", "preview") and r.get("facts")]
    if not weekly:
        return None
    preview = next((r for r in reversed(weekly) if r["report"] == "preview"), None)
    graded = next((r for r in reversed(weekly) if r["report"] == "recap" and "pickem" in r["facts"]), None)
    week = preview["week"] if preview else weekly[-1]["week"]
    open_polls = bool(preview and preview.get("pickem")) and not any(r["report"] == "recap" and r["week"] == week for r in weekly)
    return {
        "season": weekly[-1]["season"], "week": week, "start": START, "stake": STAKE, "players": players,
        "teams": {s["team_id"]: s["team"].strip() for s in weekly[-1]["facts"].get("standings") or [] if s.get("team_id")},
        "games": _lines(preview) if preview else [],
        "locks_at": (preview.get("pickem") or {}).get("first_kickoff") if preview else None,
        "channel_id": next((p["channel_id"] for r in reversed(weekly) for p in (r.get("pickem") or {}).get("polls", [])), None),
        "open_polls": preview["pickem"]["polls"] if open_polls else [],
        "graded_through": graded["week"] if graded else None,
        "leaderboard": graded["facts"]["pickem"]["season"] if graded else None,
        "pick_history": _pick_history(weekly),
        "tables": _tables(weekly),
    }


def _pick_history(weekly: list[dict]) -> dict[str, list[dict]]:
    """Each player's graded picks, by team id, week by week."""
    out: dict[str, list[dict]] = {}
    for r in weekly:
        if r["report"] == "recap" and "pickem" in r["facts"]:
            for row in r["facts"]["pickem"]["this_week"]["players"]:
                out.setdefault(row["team_id"], []).append({"week": r["week"], "points": row["points"], "picked": row["picked"],
                                                          "right": row["right"], "picks": row.get("picks", [])})
    return out


def _tables(weekly: list[dict]) -> dict | None:
    """The bracket, Toilet Bowl and odds tables from the latest post that has a bracket, as the posts draw them."""
    latest = next((r for r in reversed(weekly) if "bracket" in r["facts"]), None)
    if not latest:
        return None
    return {"from": f"week {latest['week']} {latest['report']}", "bracket": bracket_table(latest["facts"]),
            "toilet_bowl": losers_table(latest["facts"]), "odds": odds_table(latest["facts"])}
