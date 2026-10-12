"""Draft recap facts. Uses only draft-day information (no hindsight)."""

from __future__ import annotations

from collections import Counter, defaultdict

from ..models import Draft, Team


def _label(p) -> str:
    slot = f"${p.price}" if p.price else f"R{p.round}.{p.pick:02d}"
    pos = f" {p.position}" if p.position else ""
    team = f", {p.pro_team}" if p.pro_team else ""
    return f"{slot} {p.player}{pos}{team}" + (" (keeper)" if p.keeper else "")


def draft_facts(draft: Draft, teams: dict[str, Team]) -> dict:
    name = lambda tid: teams[tid].name if tid in teams else f"Team {tid}"  # noqa: E731
    by_team: dict[str, list] = defaultdict(list)
    for p in draft.picks:
        by_team[p.team_id].append(p)

    facts: dict = {
        "draft_type": draft.kind,
        "total_picks": len(draft.picks),
        "rounds": max((p.round for p in draft.picks), default=0),
        "picks_by_team": {
            name(tid): {
                "owner": teams[tid].owner if tid in teams else "",
                "picks": [_label(p) for p in picks],
                "positions": dict(Counter(p.position for p in picks if p.position)),
            }
            for tid, picks in by_team.items()
        },
    }

    if draft.kind == "auction":
        priced = [p for p in draft.picks if p.price]
        facts["most_expensive"] = [f"{p.player} ${p.price} -> {name(p.team_id)}" for p in sorted(priced, key=lambda p: -p.price)[:10]]
        facts["spend_by_team"] = {name(tid): sum(p.price or 0 for p in picks) for tid, picks in by_team.items()}
    else:
        facts["first_round"] = [f"{p.overall}. {name(p.team_id)}: {p.player} {p.position}".strip() for p in draft.picks if p.round == 1]

    first_at_pos: dict[str, str] = {}
    for p in draft.picks:
        if p.position and p.position not in first_at_pos:
            first_at_pos[p.position] = f"#{p.overall} {p.player} by {name(p.team_id)}"
    facts["first_player_at_each_position"] = first_at_pos

    # Positional runs: 3+ consecutive picks at the same position.
    runs, i = [], 0
    picks = draft.picks
    while i < len(picks):
        j = i
        while j + 1 < len(picks) and picks[j + 1].position and picks[j + 1].position == picks[i].position:
            j += 1
        if j - i + 1 >= 3:
            runs.append(f"{j - i + 1} straight {picks[i].position}s starting at pick #{picks[i].overall}")
        i = j + 1
    facts["positional_runs"] = runs

    keepers = [f"{p.player} ({name(p.team_id)})" for p in draft.picks if p.keeper]
    if keepers:
        facts["keepers"] = keepers
    return facts
