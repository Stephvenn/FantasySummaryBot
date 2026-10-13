"""Consensus dynasty values from FantasyCalc (https://fantasycalc.com, free public API).

FantasyCalc builds player and draft-pick values from real fantasy trades. Each
player has a dynasty value (long-term) and a redraft value (this season only),
plus age and a 30-day trend, keyed by Sleeper and ESPN ids. Redraft leagues use
FantasyCalc's redraft list, where both values are this-season value. One request
per league format per day; the result is cached on disk.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .models import FuturePick, LeagueInfo, RosterPlayer
from .net import DiskCache, client

URL = "https://api.fantasycalc.com/values/current"
MAX_AGE = 20 * 3600
ID_FIELDS = {"sleeper": "sleeperId", "espn": "espnId"}


@dataclass
class PlayerValue:
    name: str
    position: str
    value: int  # dynasty (long-term) value
    redraft: int  # this-season value
    age: float | None = None
    trend_30d: int = 0
    rookie_year: int | None = None


@dataclass
class ValueBook:
    """Lookup of consensus values for one league format."""

    players: dict[str, PlayerValue] = field(default_factory=dict)  # platform player id -> value
    picks: dict[str, int] = field(default_factory=dict)  # "2027 1st (Early)" -> value
    source: str = "FantasyCalc"
    # Our model's points above replacement behind each value, by player id (empty for FantasyCalc):
    # rest of season and next season, with the games they're spread over.
    surplus: dict[str, dict] = field(default_factory=dict)

    def player(self, p: RosterPlayer) -> PlayerValue:
        found = self.players.get(p.platform_id)
        if found:
            return found
        return PlayerValue(name=p.name, position=p.position, value=0, redraft=0, age=p.age)

    def pick(self, pick: FuturePick, tier: str | None = None) -> int:
        """Value of a pick; `tier` ("Early"/"Mid"/"Late") sharpens next year's picks when known."""
        base = f"{pick.season} {ordinal(pick.round)}"
        return self.picks.get(f"{base} ({tier})") or self.picks.get(base) or 0


def ordinal(n: int) -> str:
    return f"{n}{'tsnrhtdd'[(n // 10 % 10 != 1) * (n % 10 < 4) * n % 10::4]}"


def _query(info: LeagueInfo, teams: int, dynasty: bool) -> dict[str, Any]:
    ppr = min((0.0, 0.5, 1.0), key=lambda x: abs(x - info.ppr))
    return {"isDynasty": str(dynasty).lower(), "numQbs": 2 if info.superflex else 1, "numTeams": teams, "ppr": ppr}


def _http_values(params: dict[str, Any]) -> list[dict]:
    r = client("fantasycalc").get(URL, params=params)
    r.raise_for_status()
    return r.json()


SOURCES = ("fantasycalc", "model")


def load_values(
    info: LeagueInfo, teams: int, cache: DiskCache, fetch: Callable[[dict], list[dict]] | None = None, dynasty: bool = True,
    source: str = "fantasycalc", rostered: dict[str, int] | None = None,
) -> ValueBook:
    """Player and pick values for a league format: the market's (FantasyCalc) or our own model's
    (model/value.py, which also uses `rostered`: how many players the league rosters per position)."""
    if source == "model":
        from .model.value import model_book

        return model_book(info, teams, cache, dynasty, rostered)
    fetch = fetch or _http_values
    params = _query(info, teams, dynasty)
    key = "fantasycalc-" + "-".join(f"{k}{v}" for k, v in sorted(params.items()))
    rows = cache.get_or_fetch(key, lambda: fetch(params), max_age=MAX_AGE, service="fantasycalc")
    id_field = ID_FIELDS.get(info.platform, "sleeperId")
    book = ValueBook()
    for row in rows:
        p = row.get("player") or {}
        if p.get("position") == "PICK":
            book.picks[p["name"]] = int(row.get("value") or 0)
            continue
        pid = p.get(id_field)
        if pid:
            book.players[str(pid)] = PlayerValue(
                name=p.get("name", ""),
                position=p.get("position", ""),
                value=int(row.get("value") or 0),
                redraft=int(row.get("redraftValue" if dynasty else "value") or 0),
                age=p.get("maybeAge"),
                trend_30d=int(row.get("trend30Day") or 0),
                rookie_year=(p.get("maybeDraftInfo") or {}).get("year"),
            )
    return book
