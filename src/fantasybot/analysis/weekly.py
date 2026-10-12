"""Deterministic weekly stats. Everything here is pure python over models."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from statistics import mean

from ..models import Matchup, Team


@dataclass
class Result:
    week: int
    score: float
    opp_score: float
    opp_id: str
    outcome: str  # W / L / T


def completed_weeks(schedule: list[Matchup], through_week: int) -> list[int]:
    return sorted({m.week for m in schedule if m.week <= through_week and m.started})


def results_by_team(schedule: list[Matchup], through_week: int) -> dict[str, list[Result]]:
    out: dict[str, list[Result]] = defaultdict(list)
    for m in sorted(schedule, key=lambda m: m.week):
        if m.week > through_week or not m.away or not m.started:
            continue
        for me, opp in ((m.home, m.away), (m.away, m.home)):
            outcome = "W" if me.score > opp.score else "L" if me.score < opp.score else "T"
            out[me.team_id].append(Result(m.week, me.score, opp.score, opp.team_id, outcome))
    return out


def streak(results: list[Result]) -> str:
    if not results:
        return ""
    last = results[-1].outcome
    n = 0
    for r in reversed(results):
        if r.outcome != last:
            break
        n += 1
    return f"{last}{n}"


def _line(teams: dict[str, Team], side) -> dict:
    return {"team": teams[side.team_id].name, "score": round(side.score, 2)}


def game_summaries(matchups: list[Matchup], teams: dict[str, Team]) -> list[dict]:
    games = []
    for m in matchups:
        if not m.away:
            games.append({"bye": teams[m.home.team_id].name})
            continue
        g = {
            "home": _line(teams, m.home),
            "away": _line(teams, m.away),
            "playoff": m.is_playoff,
        }
        for key, side in (("home", m.home), ("away", m.away)):
            if side.projected is not None:
                g[key]["projected"] = round(side.projected, 2)
            starters = [p for p in side.lineup if p.starter]
            if starters:
                top = max(starters, key=lambda p: p.points)
                g[key]["top_player"] = f"{top.name} ({top.position}) {top.points:.1f}"
        if m.started:
            w = m.winner()
            g["winner"] = teams[w].name if w else "TIE"
            g["margin"] = round(abs(m.home.score - m.away.score), 2)
        games.append(g)
    return games


def awards(matchups: list[Matchup], teams: dict[str, Team], prior: dict[str, list[Result]]) -> dict:
    """Weekly superlatives for a completed week."""
    played = [m for m in matchups if m.away and m.started]
    if not played:
        return {}
    sides = [s for m in played for s in m.sides]
    name = lambda tid: teams[tid].name  # noqa: E731
    out: dict = {}

    hi = max(sides, key=lambda s: s.score)
    lo = min(sides, key=lambda s: s.score)
    out["high_score"] = {"team": name(hi.team_id), "score": round(hi.score, 2)}
    out["low_score"] = {"team": name(lo.team_id), "score": round(lo.score, 2)}

    margin = lambda m: abs(m.home.score - m.away.score)  # noqa: E731
    close, blow = min(played, key=margin), max(played, key=margin)
    for key, m in (("closest_game", close), ("biggest_blowout", blow)):
        w = m.winner()
        loser = m.away if w == m.home.team_id else m.home
        out[key] = {
            "winner": name(w) if w else "TIE",
            "loser": name(loser.team_id),
            "margin": round(margin(m), 2),
        }

    losers = [m.away if m.winner() == m.home.team_id else m.home for m in played if m.winner()]
    winners = [m.home if m.winner() == m.home.team_id else m.away for m in played if m.winner()]
    if losers:
        bb = max(losers, key=lambda s: s.score)
        out["bad_beat"] = {"team": name(bb.team_id), "score": round(bb.score, 2), "note": "highest score in a loss"}
    if winners:
        lw = min(winners, key=lambda s: s.score)
        out["lucky_win"] = {"team": name(lw.team_id), "score": round(lw.score, 2), "note": "lowest score in a win"}

    # How many teams would each score have beaten this week (all-play)?
    median = sorted(s.score for s in sides)[len(sides) // 2]
    out["league_median"] = round(median, 2)

    # Upsets: winner had a lower scoring average coming in.
    upsets = []
    for m in played:
        w = m.winner()
        if not w:
            continue
        l_id = m.away.team_id if w == m.home.team_id else m.home.team_id
        w_avg = mean([r.score for r in prior.get(w, [])] or [0])
        l_avg = mean([r.score for r in prior.get(l_id, [])] or [0])
        if prior.get(w) and w_avg < l_avg:
            upsets.append({"winner": name(w), "loser": name(l_id), "winner_avg_before": round(w_avg, 1), "loser_avg_before": round(l_avg, 1)})
    out["upsets"] = upsets

    starters = [(s, p) for s in sides for p in s.lineup if p.starter]
    if starters:
        s, p = max(starters, key=lambda sp: sp[1].points)
        out["player_of_the_week"] = {"player": p.name, "position": p.position, "points": round(p.points, 2), "team": name(s.team_id)}
        projected = [(s, p) for s, p in starters if p.projected]
        if projected:
            s, p = min(projected, key=lambda sp: sp[1].points - sp[1].projected)
            out["biggest_bust"] = {"player": p.name, "points": round(p.points, 2), "projected": round(p.projected, 2), "team": name(s.team_id)}
        out["bench_regret"] = bench_regret(played, teams)
    return out


def bench_regret(played: list[Matchup], teams: dict[str, Team]) -> dict | None:
    """Biggest gap where a benched player outscored a starter at the same position."""
    worst = None
    for m in played:
        for side in m.sides:
            for b in (p for p in side.lineup if not p.starter and p.position):
                same = [p for p in side.lineup if p.starter and p.position == b.position]
                if not same:
                    continue
                weakest = min(same, key=lambda p: p.points)
                gap = b.points - weakest.points
                if gap > 0 and (worst is None or gap > worst["points_left"]):
                    worst = {
                        "team": teams[side.team_id].name,
                        "benched": f"{b.name} {b.points:.1f}",
                        "started": f"{weakest.name} {weakest.points:.1f}",
                        "points_left": round(gap, 2),
                    }
    return worst


def injured_starters(matchups: list[Matchup], teams: dict[str, Team]) -> list[dict]:
    out = []
    for m in matchups:
        for side in m.sides:
            for p in side.lineup:
                if p.starter and p.injury_status:
                    out.append({"team": teams[side.team_id].name, "player": p.name, "position": p.position, "status": p.injury_status})
    return out
