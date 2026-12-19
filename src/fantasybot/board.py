"""board.json: what the Discord commands show for one league, rebuilt after every save."""

from __future__ import annotations

import hashlib
import hmac
import os

from .pickem import START, STAKE
from .writer.tables import bracket_table, losers_table, luck_table, matchups_table, odds_table, power_table, standings_table


def hidden_players(players: dict[str, str]) -> dict[str, str] | None:
    """The Discord id -> team id map with each id replaced by its keyed hash, or None without PICKEM_ID_KEY (board.json is public)."""
    key = os.environ.get("PICKEM_ID_KEY")
    if not key:
        print("PICKEM_ID_KEY is not set: board.json leaves out its players, so /balance and /mypicks won't know anyone")
        return None
    return {hmac.new(key.encode(), user.encode(), hashlib.sha256).hexdigest()[:32]: team for user, team in players.items()}


def _lines(preview: dict) -> list[dict]:
    if preview.get("pickem"):
        return [{"sides": [{k: s[k] for k in ("team", "line", "pct")} for s in p["sides"]]} for p in preview["pickem"]["polls"]]
    return [{"sides": [{"team": g[k]["team"].strip(), "line": g["odds"]["moneyline"][g[k]["team"].strip()],
                        "pct": float(g["odds"]["win_pct"][g[k]["team"].strip()].rstrip("%"))} for k in ("home", "away")],
             "spread": g["odds"]["spread"], "over_under": g["odds"]["over_under"], "favorite": g["odds"]["favorite"]}
            for g in preview["facts"].get("matchups") or [] if g.get("odds")]


def build(records: list[dict], players: dict[str, str] | None) -> dict | None:
    """What the Discord commands show for one league: this week's lines, the open polls and everyone's bankroll."""
    weekly = [r for r in records if r["report"] in ("recap", "preview") and r.get("facts")]
    if not weekly:
        return None
    preview = next((r for r in reversed(weekly) if r["report"] == "preview"), None)
    graded = next((r for r in reversed(weekly) if r["report"] == "recap" and "pickem" in r["facts"]), None)
    week = preview["week"] if preview else weekly[-1]["week"]
    open_polls = bool(preview and preview.get("pickem")) and not any(r["report"] == "recap" and r["week"] == week for r in weekly)
    return {
        "season": weekly[-1]["season"], "week": week, "start": START, "stake": STAKE,
        **({"players": players} if players is not None else {}),
        "teams": {s["team_id"]: s["team"].strip() for s in weekly[-1]["facts"].get("standings") or [] if s.get("team_id")},
        "games": _lines(preview) if preview else [],
        "locks_at": (preview.get("pickem") or {}).get("first_kickoff") if preview else None,
        "channel_id": next((p["channel_id"] for r in reversed(weekly) for p in (r.get("pickem") or {}).get("polls", [])), None),
        "open_polls": preview["pickem"]["polls"] if open_polls else [],
        "graded_through": graded["week"] if graded else None,
        "leaderboard": graded["facts"]["pickem"]["season"] if graded else None,
        "pick_history": _pick_history(weekly),
        "tables": _tables(weekly),
        "platform": weekly[-1].get("platform"), "league_id": str(weekly[-1]["league_id"]) if weekly[-1].get("league_id") else None,
        "standings": _post_table(weekly, "standings", standings_table, lambda f: all("rank" in r for r in f["standings"])),
        "power": _post_table(weekly, "standings", power_table),
        "luck": _post_table(weekly, "schedule_luck", luck_table),
        "matchups": _matchups(weekly),
        "awards": _awards(weekly),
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


def _post_table(weekly: list[dict], key: str, draw, usable=lambda facts: True) -> dict | None:
    """A table drawn as the posts draw it, from the latest post whose facts have `key`, with the post it came from."""
    latest = next((r for r in reversed(weekly) if r["facts"].get(key) and usable(r["facts"])), None)
    table = draw(latest["facts"]) if latest else ""
    return {"from": f"week {latest['week']} {latest['report']}", "table": table} if table else None


def _side(side: dict, odds: dict | None) -> dict:
    out = {"team_id": side["team_id"], "team": side["team"].strip(), "record": side["record"]}
    if side.get("projected"):
        out["projected"] = side["projected"]
    if odds:
        out["line"] = odds["moneyline"][side["team"].strip()]
    return out


def _matchups(weekly: list[dict]) -> dict | None:
    """The week's games for /matchup: the newest preview's, or the latest recap's look ahead when that is newer."""
    latest = weekly[-1]
    preview = latest["report"] == "preview"
    games = latest["facts"].get("matchups" if preview else "next_week_matchups")
    if not games:
        return None
    # Since the pick'em took over the odds, a preview keeps its lines in its polls rather than on each game.
    polled = {s["team"].strip(): s["line"] for p in ((latest.get("pickem") or {}).get("polls") or []) for s in p.get("sides", [])} if preview else {}
    rows = []
    for g in games:
        odds = g.get("odds")
        if not odds and all(g[k]["team"].strip() in polled for k in ("home", "away")):
            odds = {"moneyline": {g[k]["team"].strip(): polled[g[k]["team"].strip()] for k in ("home", "away")}}
        rows.append({"home": _side(g["home"], odds), "away": _side(g["away"], odds),
                     **({"spread": odds["spread"], "over_under": odds["over_under"]} if odds and "spread" in odds else {})})
    facts = {"matchups": games} if preview else {"next_week_matchups": games}
    return {"week": latest["week"] + (not preview), "games": rows, "table": matchups_table(facts)}


def _awards(weekly: list[dict]) -> dict | None:
    """The latest recap's awards, by team name."""
    latest = next((r for r in reversed(weekly) if r["report"] == "recap" and r["facts"].get("awards")), None)
    if not latest:
        return None
    keys = ("high_score", "low_score", "closest_game", "biggest_blowout", "player_of_the_week", "manager_of_the_week", "best_pickup")
    return {"week": latest["week"], **{k: latest["facts"]["awards"][k] for k in keys if k in latest["facts"]["awards"]}}
