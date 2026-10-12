from __future__ import annotations

from typing import Protocol

from ..models import Draft, LeagueInfo, Matchup, Team, Transaction


class Provider(Protocol):
    """Interface every fantasy platform adapter implements."""

    def info(self) -> LeagueInfo: ...

    def teams(self) -> list[Team]: ...

    def schedule(self) -> list[Matchup]:
        """Every regular-season and playoff matchup known so far, scores only (no lineups).

        Played weeks carry real scores; future weeks carry 0 and are used for playoff odds.
        """
        ...

    def matchups(self, week: int) -> list[Matchup]:
        """Matchups for one week with full lineups (starters + bench) where available."""
        ...

    def transactions(self, week: int) -> list[Transaction]: ...

    def draft(self) -> Draft | None:
        """The season's completed draft, or None if there isn't one yet."""
        ...
