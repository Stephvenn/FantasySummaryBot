"""Weekly pick'em: a Discord poll per matchup posted with the preview, scored at the recap at the posted fair odds."""

from __future__ import annotations

from datetime import datetime

from .analysis.odds import pct_text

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
    """One poll per matchup with odds: the question, and each side's team id, team, moneyline and win chance."""
    out = []
    for g in facts.get("matchups") or []:
        odds = g.get("odds")
        if not odds:
            continue
        sides = []
        for key in ("home", "away"):
            team = g[key]["team"].strip()
            sides.append({"team_id": g[key]["team_id"], "team": team, "line": odds["moneyline"][team],
                          "pct": float(odds["win_pct"][team].rstrip("%"))})
        stage = f" · {g['round']}" if g.get("round") else ""
        out.append({"question": f"Week {week} pick'em{stage}: who wins?", "sides": sides})
    return out


def lock_lines(facts: dict, posted: dict) -> None:
    """Quote the moneylines the polls locked, so the preview and the polls never disagree."""
    locked = {s["team_id"]: s for p in posted["polls"] for s in p["sides"]}
    for g in facts.get("matchups") or []:
        sides = [g.get("home") or {}, g.get("away") or {}]
        if not g.get("odds") or not all(s.get("team_id") in locked for s in sides):
            continue
        for s in sides:
            name = s["team"].strip()
            g["odds"]["moneyline"][name] = locked[s["team_id"]]["line"]
            g["odds"]["win_pct"][name] = pct_text(locked[s["team_id"]]["pct"])
        g["odds"]["favorite"] = max(sides, key=lambda s: locked[s["team_id"]]["pct"])["team"].strip()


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
    slips: dict[str, list[dict]] = {}
    games, chalk, chalk_right = [], 0, 0
    for p, v in zip(posted["polls"], votes, strict=True):
        a, b = p["sides"]
        diff = scores.get(a["team_id"], 0.0) - scores.get(b["team_id"], 0.0)
        winner = None if diff == 0 else a if diff > 0 else b
        favorite = a if a["pct"] >= b["pct"] else b
        game = {"teams": [teams.get(s["team_id"], s["team"]) for s in (a, b)], "winner": teams.get(winner["team_id"], winner["team"]) if winner else "TIE",
                "winner_line": winner["line"] if winner else None, "pays": payout(winner["pct"]) if winner else STAKE, "picked_winner": []}
        for side in (a, b):
            for owner in _pickers(v, side["answer_id"], players):
                picked[owner] = picked.get(owner, 0) + 1
                won = winner is None or side is winner
                points[owner] = points.get(owner, 0) + (game["pays"] if won else 0)
                right[owner] = right.get(owner, 0) + (winner is not None and won)
                if winner is not None and won:
                    game["picked_winner"].append(teams.get(owner, owner))
                slips.setdefault(owner, []).append({"team": teams.get(side["team_id"], side["team"]), "line": side["line"],
                                                    "result": "push" if winner is None else "won" if won else "lost",
                                                    "paid": game["pays"] if won else 0})
        if winner is None or favorite is winner:
            chalk += game["pays"]
            chalk_right += winner is not None
        games.append(game)
    rows = [{"team": teams.get(o, o), "team_id": o, "points": points[o], "right": right[o], "picked": picked[o], "picks": slips[o]} for o in picked]
    return {"games": games, "players": sorted(rows, key=lambda r: (-r["points"], -r["right"], r["team"].lower())),
            "chalk": {"points": chalk, "right": chalk_right, "picked": len(games)}}


def leaderboard(weeks: list[dict], teams: dict[str, str]) -> dict:
    """The season so far per owner, richest bankroll first (what /leaderboard shows), and the chalk's total."""
    totals: dict[str, dict] = {}
    chalk = {"points": 0, "right": 0, "picked": 0}
    for week in weeks:
        for r in week["players"]:
            row = totals.setdefault(r["team_id"], {"team_id": r["team_id"], "points": 0, "right": 0, "picked": 0, "weeks": 0})
            row["points"] += r["points"]
            row["right"] += r["right"]
            row["picked"] += r["picked"]
            row["weeks"] += 1
        for k in chalk:
            chalk[k] += week["chalk"][k]
    rows = [{"team": teams.get(o, o), **row, "bankroll": bankroll(row)} for o, row in totals.items()]
    return {"players": sorted(rows, key=lambda r: (-r["bankroll"], -r["right"], r["team"].lower())),
            "chalk": {**chalk, "bankroll": bankroll(chalk)}}


def bankroll(row: dict) -> int:
    """The season's starting money, less $100 for each pick, plus what the picks paid back."""
    return START + row["points"] - STAKE * row["picked"]

