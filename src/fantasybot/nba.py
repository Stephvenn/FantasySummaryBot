"""A live draft board for an ESPN basketball league.

The football tools run on NFL data (FantasyCalc, nflverse), which has no basketball equivalent, so
this board uses ESPN's own season projections instead. ESPN scores them with the league's scoring
settings, so a steal or a missed shot counts exactly as it does in this league. Each player's value
is his projected season total above a replacement player: the best player left once every team has
filled its roster. Picks made so far come off the board as the draft goes (refresh to update)."""

from __future__ import annotations

import json

from .config import Config
from .services import make_provider
from .trade import pick_league

STATS = ("PTS", "REB", "AST", "STL", "BLK", "TO", "FG%", "FT%", "3PM")
HIDDEN = ("BE", "IR", "UTIL", "UT")


def _fetch_players(league_obj, season: int, limit: int = 500, extra: tuple = (), ids: list[int] | None = None) -> list[dict]:
    """Every player ESPN knows about, most-owned first, with this and last season's stats scored by the league.
    `extra` adds stat splits (the weekly streaming planner asks for the last 7 and 15 days); `ids` limits it to those players."""
    stats = [f"00{season}", f"10{season}", f"00{season - 1}", *extra]
    players = {"filterSlotIds": {"value": list(range(0, 20))}, "limit": limit,
               "sortPercOwned": {"sortPriority": 1, "sortAsc": False},
               "filterStatsForTopScoringPeriodIds": {"value": 5, "additionalValue": stats}}
    if ids:
        players["filterIds"] = {"value": list(ids)}
    return league_obj.espn_request.league_get(params={"view": "kona_player_info"}, headers={"x-fantasy-filter": json.dumps({"players": players})})["players"]


def _row(raw: dict, season: int) -> dict | None:
    from espn_api.basketball.constant import POSITION_MAP, PRO_TEAM_MAP, STATS_MAP

    pl = raw["player"]
    stats = {s["id"]: s for s in pl.get("stats", [])}
    proj, last = stats.get(f"10{season}"), stats.get(f"00{season - 1}")
    if not proj or not proj.get("appliedTotal"):
        return None

    def named(entry):
        return {STATS_MAP.get(k, k): v for k, v in entry.get("averageStats", {}).items()}

    avg = named(proj)
    out = {
        "id": pl["id"], "name": pl["fullName"], "team": PRO_TEAM_MAP.get(pl.get("proTeamId"), ""),
        "slots": [POSITION_MAP[i] for i in pl.get("eligibleSlots", []) if isinstance(POSITION_MAP.get(i), str) and POSITION_MAP[i] not in HIDDEN],
        "injury": pl.get("injuryStatus", "") if pl.get("injuryStatus") not in ("ACTIVE", None) else "",
        "available": raw.get("onTeamId", 0) == 0, "total": round(proj["appliedTotal"]), "ppg": round(proj["appliedAverage"], 1),
        "games": round(proj["appliedTotal"] / proj["appliedAverage"]) if proj.get("appliedAverage") else 0,
        "mpg": round(avg.get("MPG", 0), 1), "stats": {k: round(avg[k], 3 if "%" in k else 1) for k in STATS if k in avg},
        "outlook": (pl.get("seasonOutlook") or "")[:600],
        "owned": round(pl.get("ownership", {}).get("percentOwned") or 0),
        "adp": round(pl.get("ownership", {}).get("averageDraftPosition") or 0, 1) or None,
        "adp_trend": round(pl.get("ownership", {}).get("averageDraftPositionPercentChange") or 0, 1),
    }
    out["pos"] = next((x for x in ("PG", "SG", "SF", "PF", "C") if x in out["slots"]), out["slots"][0] if out["slots"] else "")
    if last and last.get("appliedAverage"):
        la = named(last)
        out.update({"last_ppg": round(last["appliedAverage"], 1), "last_games": round(last["appliedTotal"] / last["appliedAverage"]),
                    "last_mpg": round(la.get("MPG", 0), 1)})
    if out["mpg"]:
        out["per_min"] = round(out["ppg"] / out["mpg"], 2)
    return out


def _flags(r: dict) -> list[str]:
    """Plain-language reasons a player might be mispriced."""
    out = []
    lg, lp = r.get("last_games"), r.get("last_ppg")
    if lp is not None:
        if r["ppg"] - lp >= 3:
            out.append("breakout: projected +%.1f pts/g over last season" % (r["ppg"] - lp))
        if lp - r["ppg"] >= 3:
            out.append("decline: projected %.1f pts/g below last season" % (lp - r["ppg"]))
        if r.get("last_mpg") and r["mpg"] - r["last_mpg"] >= 3:
            out.append("more minutes: +%.1f min/g" % (r["mpg"] - r["last_mpg"]))
        if r.get("last_mpg") and r["last_mpg"] - r["mpg"] >= 3:
            out.append("fewer minutes: %.1f less per game" % (r["last_mpg"] - r["mpg"]))
    if lg is not None and lg < 55:
        out.append(f"injury risk: only {lg} games last season")
    if r.get("per_min", 0) >= 1.55 and r["mpg"] <= 30:
        out.append("efficient: scores a lot per minute, upside if minutes rise")
    st = r["stats"]
    if st.get("STL", 0) + st.get("BLK", 0) >= 2.4:
        out.append("steals+blocks: worth 4 pts each here")
    if st.get("TO", 0) >= 3.5:
        out.append("turnover-prone: costs 2 pts each")
    return out


def order(team_ids: list[int], rounds: int) -> list[int]:
    """Team picking at each overall pick of a snake draft."""
    return [t for r in range(rounds) for t in (team_ids if r % 2 == 0 else team_ids[::-1])]


_leagues: dict[str, object] = {}  # one ESPN connection per league: setting it up takes ~3s, and only the team list is used from it


def nba_board(cfg: Config, league: str | None) -> dict:
    lg = pick_league(cfg, league)
    if lg.name not in _leagues:
        _leagues[lg.name] = make_provider(lg).league
    league_obj = _leagues[lg.name]
    season = lg.resolved_season()
    rows = [r for r in (_row(raw, season) for raw in _fetch_players(league_obj, season)) if r]

    teams = {t.team_id: t.team_name for t in league_obj.teams}
    mine = next((t.team_id for t in league_obj.teams if (lg.my_team or "").lower() in t.team_name.lower()), None)
    settings = league_obj.espn_request.league_get(params={"view": ["mDraftDetail", "mSettings"]})
    names = {r["id"]: r["name"] for r in rows}
    picks = [{"overall": k["overallPickNumber"], "round": k["roundId"], "team": teams.get(k["teamId"], ""), "team_id": k["teamId"],
              "player": names.get(k["playerId"], f"player {k['playerId']}"), "id": k["playerId"]}
             for k in sorted(settings.get("draftDetail", {}).get("picks", []), key=lambda k: k["overallPickNumber"]) if k.get("playerId", -1) > 0]
    taken = {k["id"] for k in picks}
    for r in rows:
        r["available"] = r["available"] and r["id"] not in taken

    n, slots = len(teams), 13  # 10 starters + 3 bench; IR spots aren't counted
    rows.sort(key=lambda r: -r["total"])
    replacement = rows[min(n * slots, len(rows)) - 1]["total"] if rows else 0
    for i, r in enumerate(rows):
        r["value"], r["rank"] = r["total"] - replacement, i + 1
        # Positive: drafters take him later (higher ADP) than his projection says he's worth, so he should come cheap.
        r["gap"] = round(r["adp"] - r["rank"]) if r["adp"] else None
        r["flags"] = _flags(r)

    draft_order = settings["settings"]["draftSettings"].get("pickOrder") or list(teams)
    seq = order(draft_order, slots)
    done = len(picks)
    mine_left = [i + 1 for i, t in enumerate(seq) if t == mine and i >= done]
    return {
        "league": lg.name, "team": teams.get(mine, lg.my_team), "replacement": replacement, "players": rows,
        "picks": picks, "my_picks": [p for p in picks if p["team_id"] == mine],
        "next_overall": done + 1, "on_the_clock": teams.get(seq[done]) if done < len(seq) else None,
        "my_next": mine_left[0] if mine_left else None, "picks_until_mine": (mine_left[0] - done - 1) if mine_left else None,
        "my_upcoming": mine_left[:6], "order": [teams.get(t, "") for t in seq],
    }
