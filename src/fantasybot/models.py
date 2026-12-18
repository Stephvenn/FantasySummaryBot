"""Sport- and platform-agnostic data models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Tiebreak = Literal["points_for", "head_to_head", "division_record", "points_against"]


@dataclass(frozen=True)
class Seeding:
    """How the platform orders teams with the same record: its tiebreakers in turn, and each team's division (winners seeded first)."""
    tiebreaks: tuple[Tiebreak, ...] = ("points_for",)
    divisions: dict[str, str] = field(default_factory=dict)

    def division_index(self, ids: list[str]) -> list[int]:
        names = sorted(set(self.divisions.values()))
        return [names.index(self.divisions[t]) for t in ids] if self.divisions else []


@dataclass
class LeagueInfo:
    name: str
    platform: str
    sport: str
    season: int
    current_week: int
    reg_season_weeks: int
    playoff_teams: int
    scoring: str = "points"
    in_season: bool = True
    faab: bool = False
    median_wins: bool = False
    dynasty: bool = False
    superflex: bool = False
    ppr: float = 1.0
    starter_slots: int = 9
    lineup: tuple[str, ...] = ()
    roster_size: int = 0
    final_week: int = 0
    faab_budget: int = 0
    seeding: Seeding = field(default_factory=Seeding)

    @property
    def last_week(self) -> int:
        return self.final_week or self.reg_season_weeks + 3


@dataclass
class Team:
    id: str
    name: str
    owner: str
    wins: int = 0
    losses: int = 0
    ties: int = 0
    points_for: float = 0.0
    points_against: float = 0.0

    @property
    def record(self) -> str:
        return f"{self.wins}-{self.losses}" + (f"-{self.ties}" if self.ties else "")


def team_name(teams: dict[str, "Team"], team_id: str) -> str:
    return teams[team_id].name if team_id in teams else "?"


@dataclass
class PlayerLine:
    name: str
    position: str = ""
    pro_team: str = ""
    points: float = 0.0
    projected: float | None = None
    injury_status: str | None = None
    starter: bool = True
    bye: bool = False
    slot: str = ""


@dataclass
class Side:
    team_id: str
    score: float = 0.0
    projected: float | None = None
    lineup: list[PlayerLine] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict) -> "Side":
        return cls(**{**d, "lineup": [PlayerLine(**p) for p in d.get("lineup") or []]})


@dataclass
class Matchup:
    week: int
    home: Side
    away: Side | None = None
    is_playoff: bool = False
    final: bool = True

    @property
    def sides(self) -> list[Side]:
        return [self.home] + ([self.away] if self.away else [])

    @property
    def labeled_sides(self) -> list[tuple[str, Side]]:
        return [("home", self.home)] + ([("away", self.away)] if self.away else [])

    @property
    def started(self) -> bool:
        return any(s.score for s in self.sides)

    def winner_side(self) -> Side | None:
        """The winning side, or None for a tie/bye/unplayed game."""
        if not self.away or not self.started or self.home.score == self.away.score:
            return None
        return self.home if self.home.score > self.away.score else self.away

    def loser_side(self) -> Side | None:
        w = self.winner_side()
        return None if w is None else (self.away if w is self.home else self.home)

    def winner(self) -> str | None:
        """Team id of the winner, or None for a tie/bye/unplayed game."""
        w = self.winner_side()
        return w.team_id if w else None

    @property
    def margin(self) -> float:
        return abs(self.home.score - self.away.score) if self.away else 0.0

    @classmethod
    def from_dict(cls, d: dict) -> "Matchup":
        return cls(
            week=d["week"],
            home=Side.from_dict(d["home"]),
            away=Side.from_dict(d["away"]) if d.get("away") else None,
            is_playoff=d.get("is_playoff", False),
            final=d.get("final", True),
        )


@dataclass
class Transaction:
    kind: str
    team_ids: list[str]
    adds: list[tuple[str, str]] = field(default_factory=list)
    drops: list[tuple[str, str]] = field(default_factory=list)
    bid: int | None = None
    picks: list[tuple[str, str]] = field(default_factory=list)
    timestamp: float | None = None
    pending: bool = False

    @classmethod
    def from_dict(cls, d: dict) -> "Transaction":
        pairs = {k: [tuple(x) for x in d.get(k) or []] for k in ("adds", "drops", "picks")}
        return cls(**{**d, **pairs})


@dataclass
class DraftPick:
    overall: int
    round: int
    pick: int
    team_id: str
    player: str
    position: str = ""
    pro_team: str = ""
    price: int | None = None
    keeper: bool = False


@dataclass
class Draft:
    kind: str
    picks: list[DraftPick] = field(default_factory=list)
    rounds: int = 0  # how many rounds the draft was set to, when the platform says


@dataclass
class DraftBoard:
    """An upcoming or in-progress draft: its order and the picks made so far."""

    kind: str
    teams: int
    rounds: int
    reversal_round: int = 0
    slot_by_team: dict[str, int] = field(default_factory=dict)
    picks: list[tuple[int, str, str]] = field(default_factory=list)
    status: str = "pre_draft"
    players: dict[str, tuple[str, str]] = field(default_factory=dict)  # player id -> (name, position), for the picks made


@dataclass
class RosterPlayer:
    platform_id: str
    name: str
    position: str = ""
    age: float | None = None


@dataclass
class FuturePick:
    season: int
    round: int
    original_team_id: str
