"""The player projection model: regression, ranking metric and leak-free features."""

from fantasybot.model import data
from fantasybot.model.backtest import spearman
from fantasybot.model.features import SeasonData, build_rows, points
from fantasybot.model.fit import Ridge
from fantasybot.net import DiskCache


def _week(pid, week, team, opp, pts, rec=0, targets=0, carries=0, pos="WR"):
    stats = dict.fromkeys(("attempts", "completions", "passing_yards", "passing_tds", "passing_interceptions", "rushing_yards",
                           "rushing_tds", "receiving_yards", "receiving_tds", "air_yards_share", "receiving_air_yards"), 0.0)
    return {"id": pid, "name": pid, "pos": pos, "week": week, "team": team, "opp": opp, **stats,
            "fantasy_points": pts, "fantasy_points_ppr": pts + rec, "receptions": rec, "targets": targets,
            "carries": carries, "target_share": targets / 30}


def _game(season, week, home, away):
    return {"season": str(season), "game_type": "REG", "week": str(week), "home_team": home, "away_team": away,
            "spread_line": "3", "total_line": "44"}


def test_ridge_recovers_a_line():
    xs = [{"a": float(i), "b": float(i % 3)} for i in range(40)]
    ys = [2 * x["a"] - x["b"] + 5 for x in xs]
    m = Ridge(("a", "b"), alpha=0.0).fit(xs, ys)
    assert abs(m.predict({"a": 10, "b": 1}) - 24) < 1e-6


def test_spearman():
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == 1.0
    assert spearman([1, 2, 3, 4], [4, 3, 2, 1]) == -1.0


def test_points_any_ppr():
    row = _week("p", 1, "A", "B", pts=10, rec=5)
    assert points(row, 1.0) == 15 and points(row, 0.5) == 12.5 and points(row, 0) == 10


def test_features_use_only_the_past_and_spot_changes():
    games = [_game(2024, w, "A", "B") for w in range(1, 5)] + [_game(2025, 1, "A", "C")]
    prev_stats = [_week("wr1", w, "A", "B", pts=15, rec=5, targets=8) for w in range(1, 5)]
    prev_stats += [_week("wr2", w, "A", "B", pts=8, rec=3, targets=6) for w in range(1, 5)]
    prev = SeasonData(2024, prev_stats, games, rec=1.0)
    rosters = {
        "wr1": {"team": "A", "pos": "WR", "name": "wr1", "birth": "1999-01-01", "years_exp": 3, "status": "ACT"},
        "wr2": {"team": "C", "pos": "WR", "name": "wr2", "birth": "1990-01-01", "years_exp": 9, "status": "RES"},  # moved, hurt
    }
    target = SeasonData(2025, [], games, rec=1.0, depth={"wr1": 1, "wr2": 2})
    rows = {r.id: r for r in build_rows(2025, {2024: prev}, rosters, target)}
    assert rows["wr1"].x["ppg1"] == 20 and rows["wr1"].x["team_change"] == 0
    assert rows["wr2"].x["team_change"] == 1.0
    assert rows["wr1"].x["starter"] == 1.0 and rows["wr2"].x["depth"] == 3.0  # on IR: counts as unlisted even if a snapshot lists him
    assert rows["wr1"].x["inactive"] == 0.0 and rows["wr2"].x["inactive"] == 1.0
    assert rows["wr1"].ppg is None  # outcomes are only attached separately, for past seasons


def test_rosters_treat_late_signings_as_free_agents(monkeypatch, tmp_path):
    def roster_row(pid, team, week, status="ACT"):
        return {"gsis_id": pid, "position": "WR", "game_type": "REG", "team": team, "week": str(week), "status": status,
                "full_name": pid, "birth_date": "1998-01-01", "draft_number": "", "years_exp": "2", "rookie_year": "2022",
                "entry_year": "2022", "sleeper_id": "", "espn_id": ""}
    rows = [roster_row("a", "A", 1), roster_row("b", "A", 1, "RES"), roster_row("c", "A", 6),
            roster_row("d", "B", 2), roster_row("a", "A", 2)]  # team B's opener was postponed to week 2
    monkeypatch.setattr(data, "_rows", lambda path: rows)
    out = data.week1_rosters(2019, DiskCache(tmp_path))
    assert out["a"]["status"] == "ACT" and out["b"]["status"] == "RES"
    assert out["c"]["status"] == "FA" and out["c"]["team"] == ""  # signed mid-season: unknown before week 1
    assert out["d"]["status"] == "ACT" and out["d"]["team"] == "B"


def test_inseason_blending():
    from fantasybot.model.project import blend_ppg, blend_share

    assert blend_ppg(15.0, 0.0, 0) == 15.0  # nothing played yet: the preseason projection
    assert blend_ppg(15.0, 5 * 25.0, 5, prior_games=3) == (15 * 3 + 125) / 8  # actual games outweigh the prior
    assert blend_share(0.9, 0, 5, prior_weeks=4) == 0.9 * 4 / 9  # missed every game so far


def test_value_above_replacement_counts_upside():
    from fantasybot.model.value import expected_above

    assert expected_above(100, 0, 80) == 20 and expected_above(70, 0, 80) == 0
    near = expected_above(80, 30, 80)
    assert 10 < near < 13  # at replacement, but could finish well above it (sd x 0.399)
    assert expected_above(150, 30, 80) > expected_above(120, 30, 80) > near


def test_replacement_reflects_lineup_and_bench():
    from fantasybot.model.value import replacement
    from fantasybot.models import LeagueInfo

    players = [{"id": f"{pos}{i}", "pos": pos, "x": 300 - 5 * i} for pos in ("QB", "RB", "WR", "TE") for i in range(60)]
    base = dict(name="L", platform="sleeper", sport="nfl", season=2026, current_week=1, reg_season_weeks=14, playoff_teams=6)
    one_qb = LeagueInfo(**base, lineup=("QB", "RB", "RB", "WR", "WR", "TE", "FLEX"), roster_size=14, starter_slots=7)
    superflex = LeagueInfo(**base, lineup=("QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "SUPER_FLEX"), roster_size=16, starter_slots=8)
    r1, r2 = replacement(players, "x", one_qb, 10), replacement(players, "x", superflex, 10)
    assert r2["QB"] < r1["QB"]  # superflex: teams roster far more QBs, so the free one is worse
    assert r1["QB"] == 300 - 5 * 20  # 10 starting QBs x (14 / 7) bench depth = 20 rostered


def test_market_gaps():
    from fantasybot.model.value import model_vs_market
    from fantasybot.values import PlayerValue, ValueBook

    def book(order):
        return ValueBook(players={pid: PlayerValue(pid, "WR", value=100 - i, redraft=0) for i, pid in enumerate(order)})

    gaps = {g["id"]: g["gap"] for g in model_vs_market(book(["c", "a", "b"]), book(["a", "b", "c"]))}
    assert gaps == {"c": 2, "a": -1, "b": -1}  # the model has c 2 spots higher than the market


def test_wins_above_replacement():
    from fantasybot.model.value import margin_sd, wins_above_replacement

    assert wins_above_replacement(0, 10, 35) == 0 and wins_above_replacement(50, 0, 35) == 0
    one = wins_above_replacement(5 * 17, 17, 35)  # 5 extra points a game for a season
    assert 0.9 < one < 1.0  # about a win: each game's coin flip becomes ~55.7%
    assert wins_above_replacement(5 * 17, 17, 20) > one  # the same points mean more in a low-variance league
    assert abs(margin_sd([100, 120, 80, 110, 90, 130, 70, 100]) - 20 * 2 ** 0.5) < 1e-9  # weekly sd 20 -> margin sd 28.3
    assert margin_sd([100]) == 25.0 * 2 ** 0.5  # too few games: a typical spread


def test_uncertainty_differs_by_position_and_games_miss_is_not_a_share():
    from fantasybot.model.value import _sd

    assert _sd(12, 14, 0, "RB") > _sd(12, 14, 0, "WR") > _sd(12, 14, 0, "TE")  # RB points per game miss most, TE least
    full = _sd(14, 17, 0, "QB")
    short = _sd(14, 4, 0, "QB")
    # A player expected to play 4 games is still uncertain by at least 2 games' worth, not 0.3 x 4.
    assert short > ((3.6 * 4) ** 2 + (14 * 2.0) ** 2) ** 0.5 - 1e-6 and short < full


def test_calibration_factors_shrink_small_position_cells_and_are_capped():
    from fantasybot.model.value import MAX_FACTOR, YEARS, fit_factors

    big = [{"group": "rookie, first round", "pos": "WR", "projected": [100.0] * (YEARS + 1), "actual": [100.0] * (YEARS + 1)} for _ in range(200)]
    few = [{"group": "rookie, first round", "pos": "QB", "projected": [10.0] * (YEARS + 1), "actual": [100.0] * (YEARS + 1)} for _ in range(3)]
    f = fit_factors(big + few, by_position=True)
    assert f["rookie, first round"][1] <= MAX_FACTOR and max(f["rookie, first round"]) <= MAX_FACTOR  # the pooled factor is capped
    assert "rookie, first round|QB" not in f  # rookies are grouped by draft slot only, never by position too
    vets = [{"group": "25-28", "pos": "QB", "projected": [10.0] * (YEARS + 1), "actual": [9.0] * (YEARS + 1)} for _ in range(3)]
    assert "25-28|QB" in fit_factors(vets, by_position=True)


def test_rookie_models_use_a_lighter_penalty_than_veteran_ones():
    from fantasybot.model.fit import Projector

    p = Projector()
    assert p.rookie_alpha < p.alpha
    assert Projector(drop=("pick",)).rookie_alpha == p.rookie_alpha


def test_depth_counts_as_unlisted_for_players_not_on_the_active_roster():
    from fantasybot.model.features import build_rows

    games = [_game(2024, w, "A", "B") for w in range(1, 5)] + [_game(2025, 1, "A", "B")]
    prev = SeasonData(2024, [_week("wr1", w, "A", "B", pts=15, rec=5, targets=8) for w in range(1, 5)], games, rec=1.0)
    rosters = {"wr1": {"team": "A", "pos": "WR", "name": "wr1", "birth": "1999-01-01", "years_exp": 3, "status": "RES"}}
    target = SeasonData(2025, [], games, rec=1.0, depth={"wr1": 1})  # a dated snapshot that still lists him as the starter
    row = build_rows(2025, {2024: prev}, rosters, target)[0]
    assert row.x["depth"] == 3.0 and row.x["starter"] == 0.0 and row.x["inactive"] == 1.0


def test_rookies_group_by_draft_slot():
    from fantasybot.model.value import age_group

    assert age_group(True, 22.0, 5) == "rookie, first round"
    assert age_group(True, 22.0, 64) == "rookie, rounds 2-3"
    assert age_group(True, 22.0, 180) == "rookie, later picks" and age_group(True, 22.0, None) == "rookie, later picks"
    assert age_group(False, 30.0, 5) == "29 and up"  # the draft slot only matters for rookies
