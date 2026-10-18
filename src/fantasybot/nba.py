"""A live draft board for an ESPN basketball league.

The football tools run on NFL data (FantasyCalc, nflverse), which has no basketball equivalent, so
this board uses ESPN's own season projections instead. ESPN scores them with the league's scoring
settings, so a steal or a missed shot counts exactly as it does in this league. Each player's value
is his projected season total above a replacement player: the best player left once every team has
filled its roster. Picks made so far come off the board as the draft goes (refresh to update)."""

from __future__ import annotations

from .config import Config
from .services import make_provider
from .trade import pick_league

STATS = ("PTS", "REB", "AST", "STL", "BLK", "TO", "FG%", "FT%", "3PM", "MIN")
_pools: dict[str, dict[int, dict]] = {}  # every player seen on the board, so drafted ones keep their value


def _row(p) -> dict | None:
    proj = p.stats.get(f"{p.stats and next(iter(p.stats)).split('_')[0]}_projected") or {}
    if not proj.get("applied_total"):
        return None
    avg = proj.get("avg", {})
    return {
        "id": p.playerId, "name": p.name, "pos": p.position, "slots": [s for s in p.eligibleSlots if s not in ("BE", "IR", "UTIL", "UT")],
        "team": p.proTeam, "injury": p.injuryStatus if p.injuryStatus not in ("ACTIVE", None) else "",
        "total": round(proj["applied_total"]), "ppg": round(proj["applied_avg"], 1),
        "games": round(proj["applied_total"] / proj["applied_avg"]) if proj.get("applied_avg") else 0,
        "stats": {k: round(avg[k], 3 if "%" in k else 1) for k in STATS if k in avg},
    }


def order(team_ids: list[int], rounds: int) -> list[int]:
    """Team picking at each overall pick of a snake draft."""
    return [t for r in range(rounds) for t in (team_ids if r % 2 == 0 else team_ids[::-1])]


def nba_board(cfg: Config, league: str | None) -> dict:
    lg = pick_league(cfg, league)
    league_obj = make_provider(lg).league
    pool = _pools.setdefault(lg.name, {})
    available = {}
    for p in league_obj.free_agents(size=500):
        row = _row(p)
        if row:
            pool.setdefault(p.playerId, row)
            available[p.playerId] = pool[p.playerId]

    teams = {t.team_id: t.team_name for t in league_obj.teams}
    mine = next((t.team_id for t in league_obj.teams if (lg.my_team or "").lower() in t.team_name.lower()), None)
    picks = [{"overall": i + 1, "round": k.round_num, "team": k.team.team_name if k.team else "", "player": k.playerName,
              "id": k.playerId} for i, k in enumerate(getattr(league_obj, "draft", None) or [])]

    n = len(teams)
    slots = 13  # 10 starters + 3 bench; IR spots aren't counted
    ranked = sorted(pool.values(), key=lambda r: -r["total"])
    replacement = ranked[min(n * slots, len(ranked)) - 1]["total"] if ranked else 0
    for r in ranked:
        r["value"] = r["total"] - replacement
        r["tier"] = 0
    rows = [dict(r, available=r["id"] in available) for r in ranked]
    for i, r in enumerate(rows):
        r["rank"] = i + 1

    draft_order = (league_obj.espn_request.get_league()["settings"]["draftSettings"].get("pickOrder") or list(teams))
    seq = order(draft_order, slots)
    done = len(picks)
    mine_left = [i + 1 for i, t in enumerate(seq) if t == mine and i >= done]
    return {
        "league": lg.name, "team": teams.get(mine, lg.my_team), "replacement": replacement, "players": rows,
        "picks": picks, "my_picks": [p for p in picks if p["team"] == teams.get(mine)],
        "next_overall": done + 1, "on_the_clock": teams.get(seq[done]) if done < len(seq) else None,
        "my_next": mine_left[0] if mine_left else None, "picks_until_mine": (mine_left[0] - done - 1) if mine_left else None,
        "my_upcoming": mine_left[:6],
    }
