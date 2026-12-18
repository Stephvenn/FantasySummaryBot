"""Deterministic weekly stats."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from statistics import mean

from ..models import Matchup, PlayerLine, Side, Team, Transaction, team_name

MIN_BLUNDER_GAP = 5.0
MIN_MOVE_POINTS = 8.0


@dataclass
class Result:
    week: int
    score: float
    opp_score: float
    opp_id: str
    outcome: str


def played(schedule: list[Matchup], through_week: int) -> list[Matchup]:
    """Games with scores up to and including `through_week`, oldest first."""
    return sorted((m for m in schedule if m.week <= through_week and m.started and m.final), key=lambda m: m.week)


def remaining_games(schedule: list[Matchup], through_week: int, last_week: int) -> list[Matchup]:
    """Regular-season games with two sides still to play after `through_week`, up to `last_week`."""
    return [m for m in schedule if m.away and through_week < m.week <= last_week and not m.is_playoff]


def scores_by_week(schedule: list[Matchup], through_week: int) -> dict[int, dict[str, float]]:
    out: dict[int, dict[str, float]] = defaultdict(dict)
    for m in played(schedule, through_week):
        for s in m.sides:
            out[m.week][s.team_id] = s.score
    return out


def scores_by_team(schedule: list[Matchup], through_week: int) -> dict[str, list[float]]:
    out: dict[str, list[float]] = defaultdict(list)
    for m in played(schedule, through_week):
        for s in m.sides:
            out[s.team_id].append(s.score)
    return out


def top_half(scores: dict[str, float]) -> set[str]:
    """Teams that beat the weekly median (median-scoring leagues award these a win)."""
    ranked = sorted(scores, key=scores.get, reverse=True)
    return set(ranked[: len(ranked) // 2])


def results_by_team(schedule: list[Matchup], through_week: int) -> dict[str, list[Result]]:
    out: dict[str, list[Result]] = defaultdict(list)
    for m in played(schedule, through_week):
        if not m.away:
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
        for key, side in m.labeled_sides:
            if side.projected is not None:
                g[key]["projected"] = round(side.projected, 2)
            starters = [p for p in side.lineup if p.starter]
            if starters:
                top = max(starters, key=lambda p: p.points)
                g[key]["top_player"] = f"{top.name} ({top.position}) {top.points:.1f}"
        if m.started:
            w = m.winner()
            g["winner"] = teams[w].name if w else "TIE"
            g["margin"] = round(m.margin, 2)
        games.append(g)
    return games


def awards(matchups: list[Matchup], teams: dict[str, Team], prior: dict[str, list[Result]]) -> dict:
    games = [m for m in matchups if m.away and m.started]
    if not games:
        return {}
    sides = [s for m in games for s in m.sides]
    name = lambda tid: teams[tid].name  # noqa: E731
    out: dict = {}

    hi = max(sides, key=lambda s: s.score)
    lo = min(sides, key=lambda s: s.score)
    out["high_score"] = {"team": name(hi.team_id), "score": round(hi.score, 2)}
    out["low_score"] = {"team": name(lo.team_id), "score": round(lo.score, 2)}

    decided = [m for m in games if m.winner_side()]
    decided_games = decided or games
    close, blow = min(decided_games, key=lambda m: m.margin), max(decided_games, key=lambda m: m.margin)
    for key, m in (("closest_game", close), ("biggest_blowout", blow)):
        w, l = m.winner_side(), m.loser_side()
        out[key] = {
            "winner": name(w.team_id) if w else "TIE",
            "loser": name(l.team_id) if l else name(m.away.team_id),
            "margin": round(m.margin, 2),
        }

    losers = [m.loser_side() for m in decided]
    winners = [m.winner_side() for m in decided]
    if losers:
        bb = max(losers, key=lambda s: s.score)
        out["bad_beat"] = {"team": name(bb.team_id), "score": round(bb.score, 2), "note": "highest score in a loss"}
    if winners:
        lw = min(winners, key=lambda s: s.score)
        out["lucky_win"] = {"team": name(lw.team_id), "score": round(lw.score, 2), "note": "lowest score in a win"}

    median = sorted(s.score for s in sides)[len(sides) // 2]
    out["league_median"] = round(median, 2)

    out["upsets"] = upsets(decided, teams, prior)
    if out["upsets"]:
        out["biggest_upset"] = out["upsets"][0]

    starters = [(s, p) for s in sides for p in s.lineup if p.starter]
    if starters:
        s, p = max(starters, key=lambda sp: sp[1].points)
        out["player_of_the_week"] = {"player": p.name, "position": p.position, "points": round(p.points, 2), "team": name(s.team_id)}
        projected = [(s, p) for s, p in starters if p.projected]
        if projected:
            s, p = min(projected, key=lambda sp: sp[1].points - sp[1].projected)
            out["biggest_bust"] = {"player": p.name, "points": round(p.points, 2), "projected": round(p.projected, 2), "team": name(s.team_id)}
        blunders = lineup_blunders(games, teams)
        if blunders:
            out["bench_regret"] = blunders[0]
    return out


def upsets(decided: list[Matchup], teams: dict[str, Team], prior: dict[str, list[Result]]) -> list[dict]:
    """Winners who were underdogs: by projection when the platform has one, else by season average."""
    out = []
    for m in decided:
        w, l = m.winner_side(), m.loser_side()
        if w.projected and l.projected:
            basis, w_exp, l_exp = "projection", w.projected, l.projected
        elif prior.get(w.team_id) and prior.get(l.team_id):
            basis = "season average"
            w_exp, l_exp = (mean(r.score for r in prior[s.team_id]) for s in (w, l))
        else:
            continue
        if w_exp < l_exp:
            out.append({
                "winner": teams[w.team_id].name, "loser": teams[l.team_id].name, "based_on": basis,
                "winner_expected": round(w_exp, 1), "loser_expected": round(l_exp, 1), "underdog_by": round(l_exp - w_exp, 1),
            })
    return sorted(out, key=lambda u: -u["underdog_by"])


def best_swap(side: Side) -> tuple[PlayerLine, PlayerLine, float] | None:
    """The benched player who outscored a same-position starter by the most: (benched, started, gap)."""
    best = None
    for b in (p for p in side.lineup if not p.starter and p.position):
        same = [p for p in side.lineup if p.starter and p.position == b.position]
        if not same:
            continue
        weakest = min(same, key=lambda p: p.points)
        gap = b.points - weakest.points
        if gap > 0 and (best is None or gap > best[2]):
            best = (b, weakest, gap)
    return best


def lineup_blunders(games: list[Matchup], teams: dict[str, Team]) -> list[dict]:
    """Every team that left real points on the bench, worst first, flagging ones that cost the game."""
    out = []
    for m in games:
        loser = m.loser_side()
        for side in m.sides:
            swap = best_swap(side)
            if not swap or swap[2] < MIN_BLUNDER_GAP:
                continue
            b, st, gap = swap
            out.append({
                "team": teams[side.team_id].name,
                "benched": f"{b.name} ({b.position}) {b.points:.1f}",
                "started_instead": f"{st.name} {st.points:.1f}",
                "points_left": round(gap, 2),
                "cost_them_the_game": side is loser and gap > m.margin,
            })
    return sorted(out, key=lambda x: -x["points_left"])


def swing_factors(games: list[Matchup], teams: dict[str, Team]) -> list[dict]:
    """What decided each game: one player carrying it, a lineup mistake, a bust, or a razor-thin margin."""
    out = []
    for m in games:
        w, l = m.winner_side(), m.loser_side()
        if not w or not (w.lineup or m.margin < 3):
            continue
        f: dict = {"winner": teams[w.team_id].name, "loser": teams[l.team_id].name, "margin": round(m.margin, 2)}
        w_starters = [p for p in w.lineup if p.starter]
        if w_starters:
            top = max(w_starters, key=lambda p: p.points)
            if top.points > m.margin:
                f["carried_by"] = f"{top.name} ({top.points:.1f}): without them, {f['winner']} loses"
        swap = best_swap(l)
        if swap and swap[2] > m.margin:
            f["loser_would_have_won_by_starting"] = f"{swap[0].name} ({swap[0].points:.1f}) over {swap[1].name} ({swap[1].points:.1f})"
        busts = [p for p in l.lineup if p.starter and p.projected and p.projected - p.points > m.margin]
        if busts:
            b = max(busts, key=lambda p: p.projected - p.points)
            f["loser_sunk_by"] = f"{b.name} scored {b.points:.1f} vs {b.projected:.1f} projected"
        if m.margin < 3:
            f["heartbreaker"] = True
        if len(f) > 3:
            out.append(f)
    return sorted(out, key=lambda f: f["margin"])


def move_impact(transactions: list[Transaction], games: list[Matchup], teams: dict[str, Team]) -> list[dict]:
    """How this week's adds and drops actually played out (e.g. dropped a guy who went off for a rival)."""
    where = {p.name: (side.team_id, p) for m in games for side in m.sides for p in side.lineup}
    name = lambda tid: team_name(teams, tid)  # noqa: E731
    out = []
    for tx in transactions:
        for player, tid in tx.adds:
            if player in where and where[player][0] == tid and where[player][1].points >= MIN_MOVE_POINTS:
                p = where[player][1]
                out.append({"team": name(tid), "move": f"added {player}", "result": f"scored {p.points:.1f}" + ("" if p.starter else " ON THE BENCH"), "points": p.points})
        for player, tid in tx.drops:
            if player in where and where[player][0] != tid and where[player][1].points >= MIN_MOVE_POINTS:
                new_tid, p = where[player]
                verb = "traded away" if tx.kind == "trade" else "dropped"
                out.append({"team": name(tid), "move": f"{verb} {player}", "result": f"who scored {p.points:.1f} for {name(new_tid)}", "points": p.points})
    return sorted(out, key=lambda x: -x["points"])


def best_pickup(transactions: list[Transaction], games: list[Matchup], teams: dict[str, Team]) -> dict | None:
    """The waiver or free-agent add who scored the most in his new team's starting lineup this week (trades don't count)."""
    started = {(side.team_id, p.name): p for m in games for side in m.sides for p in side.lineup if p.starter}
    best = None
    for tx in transactions:
        for player, tid in (() if tx.kind == "trade" else tx.adds):
            p = started.get((tid, player))
            if p and (best is None or p.points > best["points"]):
                best = {"team": team_name(teams, tid).strip(), "player": player, "position": p.position, "points": round(p.points, 2),
                        **({"faab": tx.bid} if tx.bid else {})}
    return best


def injured_starters(matchups: list[Matchup], teams: dict[str, Team]) -> list[dict]:
    out = []
    for m in matchups:
        for side in m.sides:
            for p in side.lineup:
                if p.starter and p.injury_status:
                    out.append({"team": teams[side.team_id].name, "player": p.name, "position": p.position, "status": p.injury_status})
    return out
