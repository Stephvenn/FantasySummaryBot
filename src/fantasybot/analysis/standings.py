"""The platform's standings order: record first, then its tiebreakers in turn, with division winners seeded ahead of everyone else."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from ..models import Matchup, Seeding, Team


def head_to_head(ids: Sequence[str], schedule: list[Matchup], through: int) -> tuple[np.ndarray, np.ndarray]:
    """Regular-season wins (a tie is half) and games of each team (row) against each other (column), through week `through`."""
    at = {t: i for i, t in enumerate(ids)}
    wins = np.zeros((len(ids), len(ids)))
    games = np.zeros((len(ids), len(ids)))
    for m in schedule:
        if m.is_playoff or not m.away or m.week > through or not (m.started and m.final):
            continue
        if (h := at.get(m.home.team_id)) is None or (a := at.get(m.away.team_id)) is None:
            continue
        games[h, a] += 1
        games[a, h] += 1
        share = 0.5 if m.home.score == m.away.score else float(m.home.score > m.away.score)
        wins[h, a] += share
        wins[a, h] += 1 - share
    return wins, games


def _key(rule: str, group: list[int], pf, pa, wins: np.ndarray, games: np.ndarray, division: Sequence[int]) -> list[float]:
    if rule == "points_for":
        return [round(float(pf[i]), 2) for i in group]
    if rule == "points_against":
        return [round(float(pa[i]), 2) for i in group]
    if rule == "head_to_head":
        among = np.ix_(group, group)
        played = games[among][~np.eye(len(group), dtype=bool)]
        if len(group) > 2 and len(set(played.tolist())) > 1:
            return [0.0] * len(group)
        return wins[among].sum(axis=1).tolist()
    if rule == "division_record":
        if not division:
            return [0.0] * len(group)
        mates = [[j for j in range(len(division)) if j != i and division[j] == division[i]] for i in group]
        return [float(wins[i, m].sum() / max(games[i, m].sum(), 1)) for i, m in zip(group, mates)]
    raise ValueError(f"unknown tiebreaker {rule!r}")


def _break(group: list[int], rules: Sequence[str], pf, pa, wins, games, division) -> list[int]:
    if len(group) < 2 or not rules:
        return group
    keys = dict(zip(group, _key(rules[0], group, pf, pa, wins, games, division)))
    out: list[int] = []
    for value in sorted(set(keys.values()), reverse=True):
        out += _break([i for i in group if keys[i] == value], rules[1:], pf, pa, wins, games, division)
    return out


def _by_record(group: list[int], record, rules, pf, pa, wins, games, division) -> list[int]:
    out: list[int] = []
    for value in sorted({float(record[i]) for i in group}, reverse=True):
        out += _break([i for i in group if record[i] == value], rules, pf, pa, wins, games, division)
    return out


def rank(record, pf, pa, wins: np.ndarray, games: np.ndarray, seeding: Seeding, division: Sequence[int] = ()) -> list[int]:
    """Team indexes best first; `division[i]` is team i's division (empty when the league has none)."""
    every = list(range(len(record)))
    args = (seeding.tiebreaks, pf, pa, wins, games, division)
    if not division:
        return _by_record(every, record, *args)
    winners = [_by_record([i for i in every if division[i] == d], record, *args)[0] for d in sorted(set(division))]
    return _by_record(winners, record, *args) + _by_record([i for i in every if i not in winners], record, *args)


def standings_order(teams: list[Team], schedule: list[Matchup], through: int, seeding: Seeding) -> list[Team]:
    """`teams` (records as of week `through`) in the platform's standings order, best first."""
    ids = [t.id for t in teams]
    wins, games = head_to_head(ids, schedule, through)
    record = [t.wins + 0.5 * t.ties for t in teams]
    order = rank(record, [t.points_for for t in teams], [t.points_against for t in teams], wins, games, seeding,
                 seeding.division_index(ids))
    return [teams[i] for i in order]
