"""Sport- and platform-agnostic data models.

Every provider (ESPN, Sleeper, ...) converts its raw API data into these
classes, so analysis and writing code never needs to know where data came from.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class LeagueInfo:
    name: str
    platform: str
    sport: str
    season: int
    current_week: int
    reg_season_weeks: int  # last week of the regular season
    playoff_teams: int
    scoring: str = "points"  # "points" or "categories"
    in_season: bool = True
    faab: bool = False
    median_wins: bool = False  # each week also counts a W/L vs the league median
    dynasty: bool = False
    superflex: bool = False  # 2-QB / superflex lineups (QBs worth far more in dynasty)
    ppr: float = 1.0  # points per reception
    starter_slots: int = 9  # lineup size, i.e. how many players make a team's "core"
    lineup: tuple[str, ...] = ()  # starting slots, e.g. ("QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "SUPER_FLEX")
    roster_size: int = 0  # starters + bench (excluding IR/taxi)
    final_week: int = 0  # the championship week (0 = unknown)
    faab_budget: int = 0  # each team's season FAAB budget (0 = no FAAB)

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
    bye: bool = False  # the player's NFL team doesn't play this week
    slot: str = ""  # the lineup slot a starter fills (e.g. "RB", "FLEX"), when known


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
    away: Side | None = None  # None means a bye
    is_playoff: bool = False
    final: bool = True  # False while a week that spans several days (basketball) is still being played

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
    kind: str  # "waiver", "free_agent", "trade"
    team_ids: list[str]
    adds: list[tuple[str, str]] = field(default_factory=list)  # (player name, team id)
    drops: list[tuple[str, str]] = field(default_factory=list)
    bid: int | None = None
    picks: list[tuple[str, str]] = field(default_factory=list)  # (draft pick description, receiving team id)
    timestamp: float | None = None  # epoch ms when it went through
    pending: bool = False  # an accepted trade still in its review/processing window: counts as done, but may yet be vetoed

    @classmethod
    def from_dict(cls, d: dict) -> "Transaction":
        pairs = {k: [tuple(x) for x in d.get(k) or []] for k in ("adds", "drops", "picks")}
        return cls(**{**d, **pairs})


@dataclass
class DraftPick:
    overall: int
    round: int
    pick: int  # pick within the round
    team_id: str
    player: str
    position: str = ""
    pro_team: str = ""
    price: int | None = None  # auction drafts
    keeper: bool = False


@dataclass
class Draft:
    kind: str  # "snake", "auction", "linear", ...
    picks: list[DraftPick] = field(default_factory=list)


@dataclass
class DraftBoard:
    """An upcoming or in-progress draft: its order and the picks made so far."""

    kind: str  # "snake", "linear", "auction"
    teams: int
    rounds: int
    reversal_round: int = 0  # "third-round reversal": from this round on the snake flips again
    slot_by_team: dict[str, int] = field(default_factory=dict)  # team id -> draft slot (1 = first pick)
    picks: list[tuple[int, str, str]] = field(default_factory=list)  # (overall pick, team id, platform player id)
    status: str = "pre_draft"


@dataclass
class RosterPlayer:
    platform_id: str  # the platform's own player id (Sleeper id / ESPN id)
    name: str
    position: str = ""
    age: float | None = None


@dataclass
class FuturePick:
    season: int
    round: int
    original_team_id: str  # whose pick it was originally (decides how early it's likely to be)
