"""A football league's postseason as every post sees it: the brackets set by the final regular-season standings, the bracket
games in a week, the odds of how each bracket ends, and a dynasty league's rookie draft order.

Everything is rebuilt from the standings and scores on each run, so a missed or rerun post can't leave it out of step."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from statistics import mean, pstdev

from .analysis import bracket
from .analysis.odds import american, pct_value
from .analysis.weekly import scores_by_team
from .models import LeagueInfo, Matchup, Side, Team
from .providers.base import Provider
from .season import as_of, ordered
from .weeks import nfl_games_over

FALLBACK_SD = 25.0


def final_standings(info: LeagueInfo, raw_teams: list[Team], schedule: list[Matchup]) -> list[Team]:
    """The regular-season standings that set the seeds, best first."""
    return ordered(info, as_of(raw_teams, schedule, info.reg_season_weeks, info.median_wins), schedule, info.reg_season_weeks)


def bracket_scores(provider: Provider, info: LeagueInfo, through: int) -> tuple[dict[tuple[int, str], float], set[int]]:
    """Each team's score in each playoff week up to `through`, and the weeks that are over. Scores come from every team's
    lineup, not the platform's matchups, which leave out byes and pair the other teams in their own consolation games."""
    weeks = range(info.reg_season_weeks + 1, min(info.last_week, info.current_week, through) + 1)
    scores = {(w, tid): side.score for w in weeks for tid, side in provider.lineups(w).items()}
    return scores, {w for w in weeks if nfl_games_over(info.season, w)}


def brackets(provider: Provider, info: LeagueInfo, raw_teams: list[Team], schedule: list[Matchup], losers: bool, through: int,
             as_of_week: tuple[int, dict[str, float]] | None = None) -> list[bracket.Bracket]:
    """The winners bracket, then the loser's bracket when the league plays one, with the scores through week `through` (a
    post about a week never sees a later one's, so a rerun says the same). `as_of_week` replaces one week's scores (and
    leaves that week unfinished), for a post written part-way through it."""
    reg = info.reg_season_weeks
    final = final_standings(info, raw_teams, schedule)
    winners = [t.id for t in final[:info.playoff_teams]]
    rest = [t.id for t in final[info.playoff_teams:]][::-1] if losers else []
    scores, over = bracket_scores(provider, info, through)
    if as_of_week:
        week, banked = as_of_week
        scores = {key: v for key, v in scores.items() if key[0] != week} | {(week, t): v for t, v in banked.items()}
        over = {w for w in over if w < week}
    out = [bracket.play("winners", winners, reg + 1, scores, over)]
    if rest:
        out.append(bracket.play("losers", rest, reg + 1, scores, over))
    return out


@dataclass(frozen=True)
class Spread:
    """How teams score in this league: each team's regular-season average, and how much a team's score moves week to week."""
    means: dict[str, float]
    sd: float


def spread(info: LeagueInfo, schedule: list[Matchup]) -> Spread:
    team_scores = scores_by_team(schedule, info.reg_season_weeks)
    spreads = [pstdev(s) for s in team_scores.values() if len(s) >= 3]
    sd = mean(spreads) if spreads else FALLBACK_SD
    return Spread({t: mean(s) for t, s in team_scores.items() if s}, sd if math.isfinite(sd) and sd > 0 else FALLBACK_SD)


ODDS_KEY = {"winners": "title_odds_pct", "losers": "last_place_odds_pct"}
FACTS_KEY = {"winners": "bracket", "losers": "losers_bracket"}


def sections(brs: list[bracket.Bracket], names: dict[str, str], records: dict[str, str], strength: Spread,
             chance: Callable[[bracket.Game], float | None] = lambda g: None) -> dict[str, dict]:
    """`bracket` and `losers_bracket` for the writer, each with the odds of how it ends (the champion; last place)."""
    out = {}
    for br in brs:
        section = bracket.facts(br, names, records)
        for row, g in zip(section["games"], br.games, strict=True):
            row["round_name"] = round_name(br, g)
        if br.end is None:
            odds = bracket.end_odds(br, chance, strength.means, strength.sd)
            section[ODDS_KEY[br.kind]] = [{"team": names[t], "pct": pct_value(pct), "odds": american(pct)}
                                          for t, pct in sorted(odds.items(), key=lambda x: -x[1]) if pct > 0]
        out[FACTS_KEY[br.kind]] = section
    return out


def round_name(br: bracket.Bracket, g: bracket.Game) -> str:
    to_go = br.games[-1].round - g.round
    if br.kind == "losers":
        return "Toilet Bowl final" if to_go == 0 else f"Toilet Bowl round {g.round}"
    return {0: "Championship", 1: "Semifinals", 2: "Quarterfinals"}.get(to_go, f"Round {g.round}")


def week_games(brs: list[bracket.Bracket], week: int, sides: dict[str, Side], names: dict[str, str]) -> list[tuple[Matchup, dict]]:
    """The bracket games of `week` whose teams are known, as matchups (side a is the better seed), each with its round and
    seeds. `sides` holds each team's side for the week: lineups for the week being written about, bare ids for a later one."""
    out = []
    for br in brs:
        prefix = bracket.LABELS[br.kind]["prefix"]
        for g in br.games_in(week):
            a, b = g.teams
            if a is None or b is None:
                continue
            m = Matchup(week, home=sides.get(a.team) or Side(a.team), away=sides.get(b.team) or Side(b.team), is_playoff=True, final=g.final)
            label = {"round": round_name(br, g), "seeds": {names[a.team]: f"{prefix}{a.seed}", names[b.team]: f"{prefix}{b.seed}"}}
            if (on := g.moves_on) and g.score(a) == g.score(b):
                label["tie_goes_to"] = f"{names[on.team]} moves on (the {'better' if br.kind == 'winners' else 'worse'} seed)"
            out.append((m, label))
    return out


def resting(brs: list[bracket.Bracket], week: int, names: dict[str, str]) -> dict[str, list[str]]:
    """Per bracket, the teams still in it with no game this week (a round-one bye)."""
    out = {}
    for br in brs:
        playing = {e.team for g in br.games_in(week) for e in g.teams if e}
        if (idle := [names[e.team] for e in br.alive if e.team not in playing and any(g.week > week for g in br.games)]):
            out[FACTS_KEY[br.kind]] = idle
    return out


DRAFT_RULES = ("The teams that missed the playoffs draw a lottery for the top picks (the lottery hasn't been drawn, so their "
               "order is unknown: never guess it or give odds). The champion picks last. The other playoff teams pick in "
               "between, worst regular-season record first, so the playoffs decide only who picks last. Until `champion` is "
               "known, `playoff_order` lists every playoff team without pick numbers: the champion will leave the list for "
               "`champion_pick`, and each team after it moves up one.")


def rookie_draft_order(final: list[Team], playoff_teams: int, champion: str | None) -> dict:
    """Next season's rookie draft: a lottery among the non-playoff teams, the other playoff teams worst record first, then
    the champion (a team id, None until the title is decided)."""
    lottery, playoffs = final[playoff_teams:], final[:playoff_teams]
    order = [(seed, t) for seed, t in reversed(list(enumerate(playoffs, 1))) if t.id != champion]
    first = len(lottery) + 1
    out = {
        "rules": DRAFT_RULES,
        "lottery_picks": f"1-{len(lottery)}" if len(lottery) > 1 else "1",
        "lottery_teams": [{"team": t.name, "record": t.record} for t in lottery],
        "playoff_picks": f"{first}-{len(final) - 1}",
        "playoff_order": [{"team": t.name, "record": t.record, "seed": seed} for seed, t in order],
        "champion_pick": len(final),
    }
    if champion:
        out["champion"] = next(t.name for t in playoffs if t.id == champion)
        for pick, row in enumerate(out["playoff_order"], first):
            row["pick"] = pick
    return out
