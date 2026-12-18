"""Teams that changed their name since the last post, found by team id (the one thing a rename doesn't change)."""

from __future__ import annotations


def _same(a: str, b: str) -> bool:
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


def standing(rank: int, teams: int) -> str:
    if rank <= max(1, teams // 3):
        return "top of the league"
    if rank > teams - max(1, teams // 3):
        return "bottom of the league"
    return "middle of the pack"


def rebrands(now: list[dict], before: list[dict]) -> list[dict]:
    """Each rename between two standings tables: the old and new name, and where the team stands now."""
    old = {r["team_id"]: r["team"] for r in before if r.get("team_id")}
    return [{"team_id": r["team_id"], "old_name": old[r["team_id"]].strip(), "new_name": r["team"].strip(), "record": r["record"],
             "rank": r["rank"], "standing": standing(r["rank"], len(now))}
            for r in now if r.get("team_id") in old and not _same(old[r["team_id"]], r["team"])]
