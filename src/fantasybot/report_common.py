"""Pieces every report's facts share."""

from __future__ import annotations

from .models import LeagueInfo


def league_facts(info: LeagueInfo, **extra) -> dict:
    return {
        "name": info.name,
        "platform": info.platform,
        "sport": info.sport,
        "season": info.season,
        "regular_season_weeks": info.reg_season_weeks,
        "playoff_teams": info.playoff_teams,
        **extra,
    }
