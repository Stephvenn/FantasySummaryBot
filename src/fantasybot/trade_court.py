"""Trade court: a Discord poll per trade after the recap, read back by the next recap and by Season Wrapped."""

from __future__ import annotations

from .models import Transaction

HOURS = 48
EVEN = "Even"
ANSWER_LIMIT = 55
NOTE = ("League members voted in a Discord poll on who won each trade from last week's recap, with Even as an option. `verdict` is the "
        "side with the most votes, or 'split' when the top two are tied. `votes` counts every vote. Report the verdict and the split, "
        "and roast anyone whose side lost the vote.")


def key(tx: Transaction) -> str:
    """A trade's identity across retries: the teams in it and what each one received."""
    return "|".join(sorted(f"{t}:{p}" for p, t in tx.adds + tx.picks) + sorted(tx.team_ids))


def polls(txs: list[Transaction], teams: dict[str, str], week: int) -> list[dict]:
    """One poll per settled trade: the question and each side's team id, name and what it received."""
    out = []
    for tx in txs:
        if tx.kind != "trade" or tx.pending or len(tx.team_ids) < 2:
            continue
        sides = [{"team_id": tid, "team": teams.get(tid, tid), "got": [p for p, t in tx.adds + tx.picks if t == tid]} for tid in tx.team_ids]
        out.append({"key": key(tx), "question": f"Trade court, week {week}: who won this trade?", "sides": sides})
    return out


def answer(side: dict) -> str:
    return f"{side['team']} got {', '.join(side['got']) or 'nothing'}"[:ANSWER_LIMIT]


def verdict(poll: dict, votes: dict[int, list[str]], teams: dict[str, str], week: int) -> dict | None:
    """The league's call on one trade from its votes, or None when nobody voted."""
    counts = {teams.get(s["team_id"], s["team"]): len(votes.get(s["answer_id"], [])) for s in poll["sides"]}
    counts[EVEN] = len(votes.get(poll["even_answer_id"], []))
    top = sorted(counts.values(), reverse=True)
    if not top[0]:
        return None
    winner = max(counts, key=counts.get) if top[0] > top[1] else "split"
    return {"week": week, "teams": [teams.get(s["team_id"], s["team"]) for s in poll["sides"]],
            "received": {teams.get(s["team_id"], s["team"]): s["got"] for s in poll["sides"]}, "verdict": winner, "votes": counts}


def attach(trades: list[dict], verdicts: list[dict]) -> None:
    """Put each verdict on the Wrapped trade it judged (same week, same teams) as `league_verdict`."""
    for row in trades:
        names = {s["team"] for s in row["sides"]}
        for v in verdicts:
            if v["week"] == row["week"] and set(v["teams"]) == names:
                row["league_verdict"] = {"verdict": v["verdict"], "votes": v["votes"]}
