"""Weekly pick'em: a Discord poll per matchup posted with the preview, scored at the recap at the posted fair odds."""

from __future__ import annotations

from datetime import datetime

STAKE = 100
START = 1000
ANSWER_LIMIT = 55
NOTE = ("League members picked each game in a Discord poll before the week's first kickoff. A right pick scores what $100 "
        "returns at the posted fair odds (stake included), so every pick is worth the same on average and only beating the odds "
        "gets you ahead. A wrong pick or no pick scores 0; a tied game gives the $100 back. The chalk is a pretend player who "
        "always takes the favorite.")


def payout(pct: float) -> int:
    """What a right pick scores: $100 back at fair odds, with the same 1%-99% cap as the moneylines."""
    return round(STAKE * 100 / min(max(pct, 1.0), 99.0))


def polls(facts: dict, week: int) -> list[dict]:
    """One poll per matchup with odds: the question, and each side's owner, team, moneyline and win chance."""
    out = []
    for g in facts.get("matchups") or []:
        odds = g.get("odds")
        if not odds:
            continue
        sides = []
        for key in ("home", "away"):
            team = g[key]["team"].strip()
            sides.append({"owner": g[key]["owner"], "team": team, "line": odds["moneyline"][team],
                          "pct": float(odds["win_pct"][team].rstrip("%"))})
        stage = f" · {g['round']}" if g.get("round") else ""
        out.append({"question": f"Week {week} pick'em{stage}: who wins?", "sides": sides})
    return out


def answer(side: dict) -> str:
    line = f" ({side['line']})"
    return side["team"][: ANSWER_LIMIT - len(line)] + line


def hours_open(first_kickoff: datetime, now: datetime) -> int:
    """Whole hours until the week's first kickoff: Discord polls run for whole hours, so they close at or before it."""
    return int((first_kickoff - now).total_seconds() // 3600)


def _pickers(votes: dict[int, list[str]], answer_id: int, players: dict[str, str]) -> list[str]:
    return [players[u.lower()] for u in votes.get(answer_id, []) if u.lower() in players]


def unmatched(votes: list[dict[int, list[str]]], players: dict[str, str]) -> list[str]:
    """Voters missing from the league's pickem list, so a typo there shows up."""
    return sorted({u for v in votes for users in v.values() for u in users if u.lower() not in players})


def picks(posted: dict, votes: list[dict[int, list[str]]], players: dict[str, str], teams: dict[str, str]) -> list[dict]:
    """Who picked whom in each game, by team name."""
    return [{s["team"]: [teams.get(o, o) for o in _pickers(v, s["answer_id"], players)] for s in p["sides"]}
            for p, v in zip(posted["polls"], votes, strict=True)]


def tally(posted: dict, votes: list[dict[int, list[str]]], players: dict[str, str], scores: dict[str, float],
          teams: dict[str, str]) -> dict:
    """The week scored: each game's result and payout, each player's points, and the chalk's."""
    points: dict[str, int] = {}
    right: dict[str, int] = {}
    picked: dict[str, int] = {}
    games, chalk, chalk_right = [], 0, 0
    for p, v in zip(posted["polls"], votes, strict=True):
        a, b = p["sides"]
        diff = scores.get(a["owner"], 0.0) - scores.get(b["owner"], 0.0)
        winner = None if diff == 0 else a if diff > 0 else b
        favorite = a if a["pct"] >= b["pct"] else b
        game = {"teams": [teams.get(s["owner"], s["team"]) for s in (a, b)], "winner": teams.get(winner["owner"], winner["team"]) if winner else "TIE",
                "winner_line": winner["line"] if winner else None, "pays": payout(winner["pct"]) if winner else STAKE, "picked_winner": []}
        for side in (a, b):
            for owner in _pickers(v, side["answer_id"], players):
                picked[owner] = picked.get(owner, 0) + 1
                won = winner is None or side is winner
                points[owner] = points.get(owner, 0) + (game["pays"] if won else 0)
                right[owner] = right.get(owner, 0) + (winner is not None and won)
                if winner is not None and won:
                    game["picked_winner"].append(teams.get(owner, owner))
        if winner is None or favorite is winner:
            chalk += game["pays"]
            chalk_right += winner is not None
        games.append(game)
    rows = [{"team": teams.get(o, o), "owner": o, "points": points[o], "right": right[o], "picked": picked[o]} for o in picked]
    return {"games": games, "players": sorted(rows, key=lambda r: (-r["points"], -r["right"], r["team"].lower())),
            "chalk": {"points": chalk, "right": chalk_right, "picked": len(games)}}


def leaderboard(weeks: list[dict], teams: dict[str, str]) -> dict:
    """The season so far: every week's points added up per owner, best first, and the chalk's total."""
    totals: dict[str, dict] = {}
    chalk = {"points": 0, "right": 0, "picked": 0}
    for week in weeks:
        for r in week["players"]:
            row = totals.setdefault(r["owner"], {"owner": r["owner"], "points": 0, "right": 0, "picked": 0, "weeks": 0})
            row["points"] += r["points"]
            row["right"] += r["right"]
            row["picked"] += r["picked"]
            row["weeks"] += 1
        for k in chalk:
            chalk[k] += week["chalk"][k]
    rows = [{"team": teams.get(o, o), **row, "bankroll": bankroll(row)} for o, row in totals.items()]
    return {"players": sorted(rows, key=lambda r: (-r["points"], -r["right"], r["team"].lower())),
            "chalk": {**chalk, "bankroll": bankroll(chalk)}}


def bankroll(row: dict) -> int:
    """The season's starting money, less $100 for each pick, plus what the picks paid back."""
    return START + row["points"] - STAKE * row["picked"]


def _lines(preview: dict) -> list[dict]:
    if preview.get("pickem"):
        return [{"sides": [{k: s[k] for k in ("team", "line", "pct")} for s in p["sides"]]} for p in preview["pickem"]["polls"]]
    return [{"sides": [{"team": g[k]["team"].strip(), "line": g["odds"]["moneyline"][g[k]["team"].strip()],
                        "pct": float(g["odds"]["win_pct"][g[k]["team"].strip()].rstrip("%"))} for k in ("home", "away")],
             "spread": g["odds"]["spread"], "over_under": g["odds"]["over_under"], "favorite": g["odds"]["favorite"]}
            for g in preview["facts"].get("matchups") or [] if g.get("odds")]


def board(records: list[dict], players: dict[str, str]) -> dict | None:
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
        "teams": {s["owner"]: s["team"].strip() for s in weekly[-1]["facts"].get("standings") or [] if s.get("owner")},
        "games": _lines(preview) if preview else [],
        "locks_at": (preview.get("pickem") or {}).get("first_kickoff") if preview else None,
        "open_polls": preview["pickem"]["polls"] if open_polls else [],
        "graded_through": graded["week"] if graded else None,
        "leaderboard": graded["facts"]["pickem"]["season"] if graded else None,
    }
