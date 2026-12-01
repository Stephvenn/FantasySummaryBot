"""How strong each team's roster is right now, in points per week, for the weeks still to play.

Past scores say how a team has done; this says what its current roster can do: trades and
pickups count at once, injured players and bye weeks drop out, and each player's expected points
come from the projection model (which already blends in how he's played this season).
Football only. It uses projected points, never trade values."""

from __future__ import annotations

from ..model.data import games, team_code
from ..models import LeagueInfo, PlayerLine, Side
from ..net import DiskCache
from .names import player_key
from .positions import CORE_POSITIONS, SLOT_ELIGIBLE, can_fill

# Chance a player plays when his status reads this way this week.
PLAY_CHANCE = {"OUT": 0.0, "IR": 0.0, "SUS": 0.0, "PUP": 0.0, "NFI": 0.0, "DOUBTFUL": 0.15, "D": 0.15, "QUESTIONABLE": 0.8, "Q": 0.8,
               "INJURY_RESERVE": 0.0, "SUSPENSION": 0.0, "DAY_TO_DAY": 0.85}  # the last three are ESPN's names
LONG_TERM_OUT = {"RES", "PUP", "SUS", "NFI", "CUT", "DEV"}  # NFL roster statuses that mean out for a while
TEAM_ALIASES = {"WSH": "WAS", "JAC": "JAX", "LAR": "LA", "ARZ": "ARI", "BLT": "BAL", "CLV": "CLE", "HST": "HOU"}
FADE = 0.5  # a short-term injury's effect halves each week further out
MODEL_SLOTS = {s for s in SLOT_ELIGIBLE if s not in ("K", "DEF")}  # the projection model covers QB/RB/WR/TE


def nfl_code(code: str) -> str:
    return team_code(TEAM_ALIASES.get(code, code))


def teams_playing(season: int, week: int, cache: DiskCache) -> set[str]:
    return {nfl_code(g[k]) for g in games(cache) if int(g["season"]) == season and g["game_type"] == "REG" and int(g["week"]) == week
            for k in ("home_team", "away_team")}


def index_projections(entries: list[dict]) -> tuple[dict, dict]:
    """Projection entries by (normalised name, position), and a backup-level ppg for each position."""
    idx = {(player_key(e["name"]), e["pos"]): e for e in entries}
    backup = {}
    for pos in {e["pos"] for e in entries}:
        ppgs = sorted(e["ppg"] for e in entries if e["pos"] == pos)
        backup[pos] = ppgs[len(ppgs) // 4]
    return idx, backup


def play_chance(status: str | None, weeks_ahead: int) -> float:
    p = PLAY_CHANCE.get((status or "").upper().replace(" ", ""), 1.0)
    return 1 - (1 - p) * FADE ** weeks_ahead


def player_ppg(p: PlayerLine, idx: dict, backup: dict, key: str = "ppg") -> tuple[float, dict | None]:
    e = idx.get((player_key(p.name), p.position))
    if e:
        return e[key], e
    return (p.projected if p.projected else backup.get(p.position, 0.0)), None


def lineup_total(players: list[tuple[str, float]], slots: list[str]) -> float:
    """Best lineup from (position, expected points) pairs, filling the tightest slots first."""
    pool = sorted(players, key=lambda x: -x[1])
    total = 0.0
    for slot in sorted(slots, key=lambda s: len(SLOT_ELIGIBLE.get(s, {s}))):
        pick = next((x for x in pool if can_fill(slot, x[0])), None)
        if pick:
            pool.remove(pick)
            total += pick[1]
    return total


def week_expectation(side: Side, week: int, now_week: int, ctx: dict) -> float:
    """Points this roster is expected to score in `week`, given its health now."""
    ahead = week - now_week
    playing = ctx["playing"](week)
    left = max(ctx["last_week"] - now_week + 1, 1)
    players = []
    for p in side.lineup:
        if p.position not in MODEL_SLOTS and p.position not in CORE_POSITIONS:
            continue
        ppg, entry = player_ppg(p, ctx["idx"], ctx["backup"], ctx.get("ppg_key", "ppg"))
        team = nfl_code(p.pro_team) if p.pro_team else (entry or {}).get("team", "")
        if p.bye or (playing and team and team not in playing):
            continue  # bye week (the platform's flag, else the NFL schedule: Sleeper doesn't set the flag)
        chance = play_chance(p.injury_status, ahead)
        if entry and entry.get("status", "") in LONG_TERM_OUT:
            chance = min(chance, min(1.0, entry["games_left"] / left))
        players.append((p.position, ppg * chance))
    return lineup_total(players, ctx["slots"])


def outlook(info: LeagueInfo, sides: list[Side], now_week: int, entries: list[dict], cache: DiskCache) -> dict | None:
    """Each team's expected score for every remaining regular-season week, and its strength relative to the league's average team.

    `sides` are every team's roster as of `now_week` (the coming week's lineups)."""
    if info.sport != "nfl" or not sides or not entries:
        return None
    idx, backup = index_projections(entries)
    slots = [s for s in (info.lineup or ("QB", "RB", "RB", "WR", "WR", "TE", "FLEX")) if s in MODEL_SLOTS]
    cache_weeks: dict[int, set[str]] = {}

    def playing(week: int) -> set[str]:
        if week not in cache_weeks:
            try:
                cache_weeks[week] = teams_playing(info.season, week, cache)
            except Exception:
                cache_weeks[week] = set()
        return cache_weeks[week]

    ctx = {"idx": idx, "backup": backup, "slots": slots, "playing": playing, "last_week": info.reg_season_weeks}
    weeks = list(range(now_week, info.reg_season_weeks + 1))
    mu = {s.team_id: {w: week_expectation(s, w, now_week, ctx) for w in weeks} for s in sides}
    ratio: dict[str, dict[int, float]] = {tid: {} for tid in mu}
    for w in weeks:
        avg = sum(v[w] for v in mu.values()) / len(mu) or 1.0
        for tid, v in mu.items():
            ratio[tid][w] = v[w] / avg
    return {"mu": mu, "ratio": ratio, "now_week": now_week}
