"""Pieces every report's facts share."""

from __future__ import annotations

from .models import LeagueInfo


DIVISIONS_NOTE = ("Each division's leader is seeded ahead of every other team, so `rank` in the standings is the playoff seed "
                  "order: a division leader can rank above a team with a better record.")


def league_facts(info: LeagueInfo, **extra) -> dict:
    return {
        "name": info.name,
        "platform": info.platform,
        "sport": info.sport,
        "season": info.season,
        "regular_season_weeks": info.reg_season_weeks,
        "playoff_teams": info.playoff_teams,
        **({"divisions": DIVISIONS_NOTE} if info.seeding.divisions else {}),
        **extra,
    }
