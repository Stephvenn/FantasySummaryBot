"""Monte Carlo playoff odds.

Each simulated season first draws every team's "true" scoring level (their
average so far, pulled toward the league average and blurred by how few games
we've seen), then plays out the remaining regular-season games with weekly
noise. Seeds are decided by wins, then points for (divisions are ignored).
"""

from __future__ import annotations

import random
from collections import defaultdict
from statistics import mean, pstdev

from ..models import LeagueInfo, Matchup, Team
from .weekly import scores_by_team, top_half


# How much of a team's expected score comes from its current roster rather than its past scores.
# A prior, not a tuned value: on this season's finished weeks (about 90 team-weeks) a blend beat history alone by
# only ~2%, and the best weight could be anywhere from 0 to 1. Weekly scores are noisy, so history keeps most of the say.
ROSTER_WEIGHT = 0.25
ROSTER_MISS = 0.06  # sd of the roster estimate's error, as a share of the average team score


def playoff_odds(
    info: LeagueInfo,
    teams: list[Team],
    schedule: list[Matchup],
    through_week: int,
    sims: int = 10_000,
    seed: int | None = 42,
    strength: dict[str, float] | None = None,
    roster: dict[str, dict[int, float]] | None = None,
    roster_weight: float = ROSTER_WEIGHT,
) -> list[dict]:
    """`strength` scales a team's expected score in remaining games (e.g. 1.05 = 5% better after a trade).

    `roster` (analysis/strength.py): each team's current-roster strength per remaining week, as a
    ratio to the average team (injuries and byes included). It is blended with the team's scoring
    history, `roster_weight` of the way."""
    rng = random.Random(seed)
    history = scores_by_team(schedule, through_week)

    all_scores = [x for v in history.values() for x in v] or [100.0]
    league_sd = pstdev(all_scores) or 1.0
    league_avg = mean(all_scores)
    dist = {}
    for t in teams:
        h = history.get(t.id, [])
        n = len(h)
        # Regress toward the league average: after 4 games a team's average counts half.
        weight = n / (n + 4)
        mu = (weight * (mean(h) if h else league_avg) + (1 - weight) * league_avg) * (strength or {}).get(t.id, 1.0)
        # Weekly noise: mostly the league-wide spread (team spreads are unreliable on few games).
        sd = (pstdev(h) * n + league_sd * 4) / (n + 4) if n else league_sd
        # Uncertainty in the team's true level shrinks as games accumulate.
        level_sd = league_sd / ((n + 4) ** 0.5)
        dist[t.id] = (mu, sd, level_sd)

    blend = roster_weight if roster and all(t.id in roster for t in teams) else 0.0
    base = {t.id: (t.wins + 0.5 * t.ties, t.points_for) for t in teams}
    made = defaultdict(int)
    top_seed = defaultdict(int)
    n_teams = min(info.playoff_teams, len(teams))

    by_week: dict[int, list[tuple[str, str]]] = defaultdict(list)
    for m in schedule:
        if m.away and through_week < m.week <= info.reg_season_weeks and not m.is_playoff:
            by_week[m.week].append((m.home.team_id, m.away.team_id))

    for _ in range(sims):
        wins = {tid: w for tid, (w, _) in base.items()}
        pf = {tid: p for tid, (_, p) in base.items()}
        level = {tid: rng.gauss(mu, lsd) for tid, (mu, _, lsd) in dist.items()}
        # How far off the roster estimate is for each team this simulation (it's a model, not a sure thing).
        miss = {tid: rng.gauss(0, ROSTER_MISS * league_avg) for tid in dist} if blend else {}
        for week, games in by_week.items():
            mean_for = (lambda tid: (1 - blend) * level[tid] + blend * (league_avg * roster[tid].get(week, 1.0) + miss[tid])) if blend else (lambda tid: level[tid])
            week_scores = {}
            for a, b in games:
                if info.scoring == "categories":
                    # No score distribution for category leagues: use win rate.
                    pa = (base[a][0] + 1) / (base[a][0] + base[b][0] + 2)
                    wins[a if rng.random() < pa else b] += 1
                    continue
                sa = rng.gauss(mean_for(a), dist[a][1])
                sb = rng.gauss(mean_for(b), dist[b][1])
                pf[a] += sa
                pf[b] += sb
                wins[a if sa > sb else b] += 1
                week_scores[a], week_scores[b] = sa, sb
            if info.median_wins and week_scores:
                for tid in top_half(week_scores):
                    wins[tid] += 1
        order = sorted(wins, key=lambda tid: (wins[tid], pf[tid]), reverse=True)
        for tid in order[:n_teams]:
            made[tid] += 1
        top_seed[order[0]] += 1

    rows = [
        {
            "team": t.name,
            "record": t.record,
            "playoff_pct": round(100 * made[t.id] / sims, 1),
            "top_seed_pct": round(100 * top_seed[t.id] / sims, 1),
        }
        for t in teams
    ]
    rows.sort(key=lambda r: (r["playoff_pct"], r["top_seed_pct"]), reverse=True)
    return rows


def clinch_status(info: LeagueInfo, teams: list[Team], schedule: list[Matchup], through_week: int) -> dict[str, str]:
    """Mathematical (not simulated) playoff status by team id: "clinched_top_seed", "clinched",
    "eliminated" or "". Points tiebreakers are unknown until played, so ties count against
    clinching and in favour of staying alive: a status here is certain."""
    remaining = defaultdict(int)
    for m in schedule:
        if m.away and through_week < m.week <= info.reg_season_weeks and not m.is_playoff:
            remaining[m.home.team_id] += 1
            remaining[m.away.team_id] += 1
    weeks_left = max(info.reg_season_weeks - through_week, 0)
    spots = min(info.playoff_teams, len(teams))
    if not weeks_left:  # regular season over: the standings (with points tiebreaks) are final
        order = sorted(teams, key=lambda t: (t.wins + 0.5 * t.ties, t.points_for), reverse=True)
        return {t.id: "clinched_top_seed" if i == 0 else "clinched" if i < spots else "eliminated" for i, t in enumerate(order)}
    now = {t.id: t.wins + 0.5 * t.ties for t in teams}
    best = {t.id: now[t.id] + remaining[t.id] + (weeks_left if info.median_wins else 0) for t in teams}
    out = {}
    for t in teams:
        could_catch = sum(best[o.id] >= now[t.id] for o in teams if o.id != t.id)
        surely_ahead = sum(now[o.id] > best[t.id] for o in teams if o.id != t.id)
        out[t.id] = (
            "clinched_top_seed" if could_catch == 0 else
            "clinched" if could_catch < spots else
            "eliminated" if surely_ahead >= spots else ""
        )
    return out


def playoff_alerts(before: dict[str, str], after: dict[str, str], names: dict[str, str]) -> list[str]:
    """What changed this week: newly clinched or eliminated teams."""
    text = {"clinched_top_seed": "clinched the #1 seed", "clinched": "clinched a playoff spot", "eliminated": "was eliminated from playoff contention"}
    return [f"{names[tid]} {text[s]}" for tid, s in after.items() if s and s != before.get(tid) and tid in names]
