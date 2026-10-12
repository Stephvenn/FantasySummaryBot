from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Protocol

from ..models import Draft, LeagueInfo, Matchup, Team, Transaction
from ..net import DiskCache
from ..weeks import in_nfl_week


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


# Bump when the shape or logic behind cached data changes, so stale entries are refetched.
CACHE_VERSION = 2


class CachingMixin:
    """Finished weeks never change, so their data is fetched once and kept on disk."""

    platform: str
    league_id: str
    cache: DiskCache

    def _init_cache(self, cache_dir: str | Path) -> None:
        self.cache = DiskCache(cache_dir)

    def info(self) -> LeagueInfo: ...

    def cached_week(self, kind: str, week: int, fetch: Callable[[], Any], encode=None, decode=None) -> Any:
        info = self.info()
        if week >= info.current_week:  # current/future weeks are still changing
            return fetch()
        key = f"v{CACHE_VERSION}-{self.platform}-{self.league_id}-{info.season}-{kind}-w{week}"
        raw = self.cache.get_or_fetch(key, lambda: encode(fetch()) if encode else fetch(), service=self.platform)
        return decode(raw) if decode else raw

    def cached_matchups(self, week: int, fetch: Callable[[], list[Matchup]]) -> list[Matchup]:
        return self.cached_week("matchups", week, fetch, lambda ms: [asdict(m) for m in ms], lambda raw: [Matchup.from_dict(d) for d in raw])

    # --- transactions, bucketed into the game week they actually happened in ---------

    def _fetch_period(self, period: int) -> list[Transaction]:
        """One platform period's moves (Sleeper leg / ESPN scoring period). Implemented per platform."""
        raise NotImplementedError

    def _periods_around(self, week: int) -> list[int]:
        """Platform periods that can contain moves made during game week `week`."""
        return [p for p in (week - 1, week) if p >= 1]

    def transactions(self, week: int) -> list[Transaction]:
        return self.cached_week(
            "transactions", week, lambda: self._moves_in_week(week),
            lambda ts: [asdict(t) for t in ts], lambda raw: [Transaction.from_dict(d) for d in raw],
        )

    def _moves_in_week(self, week: int) -> list[Transaction]:
        info = self.info()
        if info.sport != "nfl":  # no fixed weekly calendar to bucket by; trust the platform's periods
            return self._fetch_period(week)
        seen, out = set(), []
        for period in self._periods_around(week):
            for tx in self._fetch_period(period):
                key = (tx.timestamp, tuple(tx.adds), tuple(tx.drops), tuple(tx.picks))
                if key not in seen and in_nfl_week(tx.timestamp, info.season, week):
                    seen.add(key)
                    out.append(tx)
        return sorted(out, key=lambda t: t.timestamp or 0)
