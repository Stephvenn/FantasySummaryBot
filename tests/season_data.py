"""A hand-built four-team season (three games each) that the season-review and season-memory tests read."""

from types import SimpleNamespace

from fantasybot.models import Draft, DraftPick, LeagueInfo, Matchup, PlayerLine, Side, Team, Transaction

NAMES = {"1": "Ace", "2": "Bolt", "3": "Cobra", "4": "Dune"}
SCORES = {
    1: [("1", 100, "2", 80), ("3", 90, "4", 65)],
    2: [("1", 120, "3", 55), ("2", 110, "4", 50)],
    3: [("1", 70, "2", 95), ("3", 100, "4", 65)],
}
# Dune leans on one quarterback; extras are players with their own points in the weeks given.
QB_SHARE = {"4": 0.9}
EXTRAS = {
    ("1", 2): [("Traded Guy", "RB", 20.0, True)], ("1", 3): [("Traded Guy", "RB", 20.0, True)],
    ("3", 2): [("Other Guy", "RB", 5.0, True)], ("3", 3): [("Other Guy", "RB", 5.0, True)],
    ("2", 2): [("Pickup", "TE", 15.0, True)], ("2", 3): [("Pickup", "TE", 15.0, True)],
    ("4", 1): [("Benchy", "WR", 40.0, False)],
}


def side(team_id: str, week: int, score: float) -> Side:
    qb = QB_SHARE.get(team_id, 0.6)
    lineup = [PlayerLine(f"QB {NAMES[team_id]}", "QB", "KC", round(score * qb, 2), starter=True, slot="QB"),
              PlayerLine(f"WR {NAMES[team_id]}", "WR", "KC", round(score * (1 - qb), 2), starter=True, slot="WR")]
    lineup += [PlayerLine(n, pos, "KC", pts, starter=st, slot="FLEX" if st else "") for n, pos, pts, st in EXTRAS.get((team_id, week), [])]
    return Side(team_id, score, lineup=lineup)


def games() -> dict[int, list[Matchup]]:
    return {w: [Matchup(w, side(a, w, sa), side(b, w, sb)) for a, sa, b, sb in rows] for w, rows in SCORES.items()}


def transactions() -> list[Transaction]:
    return [Transaction("trade", ["1", "3"], adds=[("Traded Guy", "1"), ("Other Guy", "3")]),
            Transaction("waiver", ["2"], adds=[("Pickup", "2")], bid=20),
            Transaction("free_agent", ["4"], drops=[("Pickup", "4")])]


def draft() -> Draft:
    return Draft("snake", [DraftPick(1, 1, 1, "4", "Pickup"), DraftPick(2, 1, 2, "1", "QB Ace"),
                           DraftPick(3, 1, 3, "3", "Traded Guy"), DraftPick(4, 2, 1, "2", "Nobody")])


def provider(season: int = 2026, names: dict[str, str] | None = None, with_playoffs: bool = False) -> SimpleNamespace:
    info = LeagueInfo(name="Test", platform="espn", sport="nfl", season=season, current_week=4, reg_season_weeks=3, playoff_teams=2,
                      starter_slots=2, final_week=3)
    by_week = games()
    teams = [Team(id=i, name=(names or NAMES)[i], owner="") for i in NAMES]
    return SimpleNamespace(
        info=lambda: info, teams=lambda: teams, schedule=lambda: [m for w in by_week.values() for m in w],
        matchups=lambda w: by_week.get(w, []), lineups=lambda w: {s.team_id: s for m in by_week.get(w, []) for s in m.sides},
        transactions=lambda w: transactions() if w == 2 else [], champion=lambda: "1", draft=lambda: draft())
