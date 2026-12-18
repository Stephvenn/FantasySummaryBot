from __future__ import annotations

from dataclasses import asdict
from typing import Any, Callable, Protocol

from ..models import Draft, DraftBoard, FuturePick, LeagueInfo, Matchup, RosterPlayer, Side, Team, Transaction
from ..net import DiskCache
from ..weeks import in_nfl_week


class Provider(Protocol):
    """Interface every fantasy platform adapter implements."""

    def info(self) -> LeagueInfo: ...

    def teams(self) -> list[Team]: ...

    def schedule(self) -> list[Matchup]:
        """Every regular-season and playoff matchup known so far, scores only (no lineups)."""
        ...

    def matchups(self, week: int) -> list[Matchup]:
        """Matchups for one week with full lineups (starters + bench) where available."""
        ...

    def lineups(self, week: int) -> dict[str, Side]:
        """Every team's side in week `week` with its lineup, keyed by team id, whether or not the platform gave it a matchup
        (a playoff bye has none)."""
        ...

    def transactions(self, week: int) -> list[Transaction]: ...

    def draft(self) -> Draft | None:
        """The season's completed draft, or None if there isn't one yet."""
        ...

    def rosters(self) -> dict[str, list[RosterPlayer]]:
        """Every player on every team (starters, bench, IR, taxi), by team id."""
        ...

    def future_picks(self) -> dict[str, list[FuturePick]]:
        """Future rookie-draft picks each team currently owns (empty for non-dynasty platforms)."""
        ...

    def champion(self) -> str | None:
        """Team id of the league champion once the final is played, else None."""
        ...

    def faab_left(self) -> dict[str, int]:
        """Each team's remaining FAAB budget by team id (empty if the league doesn't use FAAB)."""
        ...

    def upcoming_draft(self) -> DraftBoard | None:
        """The league's next (or in-progress) draft, or None if the platform doesn't expose one."""
        ...


# Bump when the shape or logic behind cached data changes, so stale entries are refetched.
CACHE_VERSION = 4


class PartialResult(Exception):
    """A fetch that mostly worked: `value` is what was got."""

    def __init__(self, value):
        super().__init__("incomplete result")
        self.value = value


class CachingMixin:
    """Finished weeks never change, so their data is fetched once and kept on disk."""

    platform: str
    league_id: str
    cache: DiskCache

    def info(self) -> LeagueInfo: ...

    def cached_week(self, kind: str, week: int, fetch: Callable[[], Any], encode=None, decode=None) -> Any:
        """A PartialResult from `fetch` is returned but never kept, so the next call asks the platform again."""
        memo = self.__dict__.setdefault("_week_memo", {})
        if (kind, week) not in memo:
            info = self.info()
            get = (lambda: encode(fetch())) if encode else fetch
            try:
                if week >= info.current_week:
                    memo[(kind, week)] = get()
                else:
                    key = f"v{CACHE_VERSION}-{self.platform}-{getattr(self, 'sport', '') or ''}-{self.league_id}-{info.season}-{kind}-w{week}"
                    memo[(kind, week)] = self.cache.get_or_fetch(key, get, service=self.platform)
            except PartialResult as partial:
                raw = encode(partial.value) if encode else partial.value
                return decode(raw) if decode else raw
        return decode(memo[(kind, week)]) if decode else memo[(kind, week)]

    def cached_matchups(self, week: int, fetch: Callable[[], list[Matchup]]) -> list[Matchup]:
        return self.cached_week("matchups", week, fetch, lambda ms: [asdict(m) for m in ms], lambda raw: [Matchup.from_dict(d) for d in raw])


    def _fetch_period(self, period: int) -> list[Transaction]:
        """One platform period's moves (Sleeper leg / ESPN scoring period)."""
        raise NotImplementedError

    def _periods_around(self, week: int) -> list[int]:
        """Platform periods that can contain moves made during game week `week`."""
        return [p for p in (week - 1, week) if p >= 1]

    def transactions(self, week: int) -> list[Transaction]:
        return self.cached_week(
            "transactions", week, lambda: self._moves_in_week(week),
            lambda ts: [asdict(t) for t in ts], lambda raw: [Transaction.from_dict(d) for d in raw],
        )

    def _period_moves(self, period: int) -> tuple[list[Transaction], bool]:
        """One period's moves and whether they came back whole; whole periods are kept for the rest of the run."""
        memo = self.__dict__.setdefault("_period_memo", {})
        if period in memo:
            return memo[period], True
        self.fetch_failed = False
        moves = self._fetch_period(period)
        if not self.fetch_failed:
            memo[period] = moves
        return moves, not self.fetch_failed

    def _moves_in_week(self, week: int) -> list[Transaction]:
        info = self.info()
        football = info.sport == "nfl"
        seen, out, whole = set(), [], True
        for period in self._periods_around(week) if football else [week]:
            moves, ok = self._period_moves(period)
            whole = whole and ok
            for tx in moves:
                key = (tx.timestamp, tuple(tx.adds), tuple(tx.drops), tuple(tx.picks))
                if football and (key in seen or not in_nfl_week(tx.timestamp, info.season, week)):
                    continue
                seen.add(key)
                out.append(tx)
        if football:
            out.sort(key=lambda t: t.timestamp or 0)
        if not whole:
            raise PartialResult(out)
        return out
