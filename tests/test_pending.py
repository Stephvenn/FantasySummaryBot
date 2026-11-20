"""Pending trades applied hypothetically to rosters and the coming week's projections."""

from fantasybot.analysis.pending import apply_pending_trades, apply_to_matchups
from fantasybot.models import Matchup, PlayerLine, Side, Transaction


def pl(name, pos, proj, starter=False, slot=""):
    return PlayerLine(name=name, position=pos, projected=proj, starter=starter, slot=slot)


def sides():
    a = Side("1", projected=20.0, lineup=[pl("A-RB", "RB", 12, True, "RB"), pl("A-WR", "WR", 8, True, "WR"), pl("A-bench", "RB", 3)])
    b = Side("2", projected=30.0, lineup=[pl("Star", "RB", 20, True, "RB"), pl("B-WR", "WR", 10, True, "WR")])
    return a, b


TRADE = Transaction(kind="trade", team_ids=["1", "2"], adds=[("Star", "1"), ("A-bench", "2")], pending=True)


def test_traded_player_starts_if_projected_higher_and_projections_move():
    a, b = sides()
    na, nb = apply_pending_trades([a, b], [TRADE], reproject=True)
    assert {p.name for p in na.lineup if p.starter} == {"Star", "A-WR"}
    assert na.projected == 28.0  # 20 + (20 - 12)
    assert nb.projected == 13.0  # lost its 20-point star; the 3-point bench RB steps in beside the 10-point WR
    assert a.lineup[0].name == "A-RB" and a.projected == 20.0  # the originals are untouched


def test_traded_player_stays_on_bench_if_not_better():
    a, b = sides()
    b.lineup[0].projected = 5
    na, _ = apply_pending_trades([a, b], [TRADE], reproject=True)
    assert "Star" not in {p.name for p in na.lineup if p.starter}


def test_roster_only_move_without_reprojecting():
    a, b = sides()
    na, nb = apply_pending_trades([a, b], [TRADE])
    assert "Star" in {p.name for p in na.lineup} and "Star" not in {p.name for p in nb.lineup}
    assert na.projected == 20.0


def test_completed_trades_are_not_applied():
    a, b = sides()
    done = Transaction(kind="trade", team_ids=["1", "2"], adds=[("Star", "1")], pending=False)
    assert apply_pending_trades([a, b], [done]) == [a, b]


def test_matchups_are_adjusted_even_after_some_games_have_started():
    a, b = sides()
    a.score = 15.0  # Thursday's game is in the books
    m = apply_to_matchups([Matchup(week=11, home=a, away=b)], [TRADE])[0]
    assert m.home.projected == 28.0 and m.away.projected == 13.0 and m.home.score == 15.0


def test_trade_partners_in_different_matchups():
    a, b = sides()
    c, d = Side("3", projected=11.0, lineup=[pl("C-RB", "RB", 11, True, "RB")]), Side("4", projected=9.0, lineup=[pl("D-RB", "RB", 9, True, "RB")])
    games = apply_to_matchups([Matchup(week=11, home=a, away=c), Matchup(week=11, home=b, away=d)], [TRADE])
    assert games[0].home.projected == 28.0 and games[1].home.projected == 13.0
    assert games[0].away.projected == 11.0  # a team not in the trade is unchanged
