"""The weekly basketball streaming plan: pure planning logic, then the ESPN fetch against a stand-in league."""

from types import SimpleNamespace as NS

import pytest

from fantasybot.analysis.streaming import (Player, Stint, back_from_injury, day_lineup, expected_minutes, game_spread, minutes_gained, plan_moves,
                                           play_prob, points_per_minute, side_spread, this_week_weight, week_spread, week_total,
                                           win_chance)
from fantasybot.config import Config, LeagueConfig
from fantasybot.stream import format_plan, streaming_plan

SLOTS = {"G": 1, "F": 1, "UT": 1}
ALL = frozenset({"G", "F", "UT"})
A, B = 1, 2
DAYS = [1, 2, 3, 4, 5, 6, 7]
GAMES = {A: {1, 2, 3}, B: {4, 5, 6, 7}}


def pl(pid, name, team, value, slots=ALL, next_value=None):
    return Player(pid, name, team, slots, value, value, next_value=next_value)


def test_the_rate_leans_on_the_projection_when_the_recent_sample_is_small():
    assert points_per_minute([(30, 10)]) == 3.0
    assert points_per_minute([(30, 10)], (1000, 1000)) == pytest.approx((30 + 150 * 1.0) / (10 + 150))
    assert points_per_minute([(0, 0)]) == 0 and points_per_minute([]) == 0
    hot_lately = points_per_minute([(100, 50), (100, 50), (200, 200)])
    assert hot_lately > 1.0


def test_minutes_come_from_the_last_games_first():
    assert expected_minutes([30, 32, 34], 20, 4, 25, 25) == 32
    assert expected_minutes([30, 32], 28, 4, 25, 25) == 28
    assert expected_minutes([], None, 0, 25, 30) == 25 and expected_minutes([], None, 0, None, 30) == 30


def test_a_player_back_from_injury_is_counted_at_his_usual_minutes():
    assert back_from_injury([19, 7, 28], 28.6, 2)
    assert expected_minutes([19, 7, 28], 14, 3, 28.6, 28, missed=2) == pytest.approx(0.85 * 28.6)
    assert expected_minutes([30, 6, 31, 29, 32], 25, 4, 30, 30) == pytest.approx(30.5)
    assert expected_minutes([33, 35, 34, 36], 34, 4, 34, 34, missed=1) == pytest.approx(34.5)
    assert not back_from_injury([6, 4, 3], 10, 2)


def test_win_chance_follows_the_margin_and_the_spread():
    assert win_chance(1000, 1000, 80, 80) == pytest.approx(0.5)
    assert win_chance(1100, 1000, 80, 80) > win_chance(1050, 1000, 80, 80) > 0.5 > win_chance(950, 1000, 80, 80)
    assert win_chance(1100, 1000, 40, 40) > win_chance(1100, 1000, 120, 120)
    assert win_chance(1100, 1000, 0, 0) == 1 and win_chance(900, 1000, 0, 0) == 0
    assert win_chance(1600, 1100, 80, 80) > 0.99


def test_a_sides_spread_includes_how_wrong_the_expectation_can_be():
    assert side_spread(0, 1000) == pytest.approx(110)
    assert side_spread(87, 1283) > 87 and side_spread(87, 1283) == pytest.approx(166, abs=1)
    mine, theirs = side_spread(87, 1283), side_spread(62, 1138)
    assert 0.88 < win_chance(1624, 1311, mine, theirs) < 0.96
    assert win_chance(1624, 1311, 87, 62) > 0.99


def test_this_weeks_points_count_for_less_the_more_lopsided_the_matchup():
    even = this_week_weight(1000, 1000, 150, 150)
    assert even == 1.0
    leads = [this_week_weight(1000 + lead, 1000, 150, 150) for lead in (0, 100, 200, 300, 600)]
    assert leads == sorted(leads, reverse=True) and leads[0] == 1.0
    assert this_week_weight(1000, 1600, 150, 150) == this_week_weight(1600, 1000, 150, 150)
    assert this_week_weight(5000, 1000, 150, 150) == pytest.approx(0.05)
    assert 0.3 < this_week_weight(1624, 1311, side_spread(87, 1283), side_spread(62, 1138)) < 0.45


def test_a_players_spread_comes_from_his_recent_games():
    assert game_spread([30, 40, 35], 30) == pytest.approx(5.0)
    assert game_spread([30, 40], 30) == pytest.approx(0.3 * 30)
    assert game_spread([30, 30, 30, 30, 30], 30) == pytest.approx(0.15 * 30)
    steady, streaky = Player(1, "S", A, ALL, 30, spread=3), Player(2, "T", A, ALL, 30, spread=15)
    stints = lambda p: [Stint(p, 1, 7)]  # noqa: E731
    assert week_spread(stints(streaky), DAYS, {A: {1, 2, 3}}, {"UT": 1}) > week_spread(stints(steady), DAYS, {A: {1, 2, 3}}, {"UT": 1})
    assert week_spread(stints(steady), DAYS, {A: {1, 2, 3}}, {"UT": 1}) == pytest.approx(3 * 3 ** 0.5)
    assert week_spread(stints(steady), DAYS, {A: set()}, {"UT": 1}) == 0


def test_a_decided_week_is_judged_on_next_week():
    games = {A: {1, 2, 3}, B: {4, 5, 6, 7}, 3: set(range(8, 15))}
    roster = [pl(1, "A-low", A, 10, next_value=10)]
    free = [pl(10, "This-week", B, 30, next_value=0), pl(11, "Next-week", 3, 30, next_value=30)]
    args = (roster, free, DAYS, games, {"UT": 1}, 1, set())
    close = plan_moves(*args, next_days=list(range(8, 15)), lookahead=0.5)
    assert close["moves"][0]["add"] == "This-week"
    decided = plan_moves(*args, next_days=list(range(8, 15)), lookahead=1.0, this_weight=0.1)
    assert decided["moves"][0]["add"] == "Next-week" and decided["moves"][0]["points"] <= 0
    assert decided["moves"][0]["day"] == DAYS[-1]
    assert decided["moves"][0]["next_week_points"] > 0


def test_injured_players_are_discounted_and_out_ones_score_nothing():
    assert play_prob("OUT") == 0 and play_prob("INJURY_RESERVE") == 0
    assert 0 < play_prob("DAY_TO_DAY") < 1 and play_prob(None) == 1


def test_an_absent_teammates_minutes_go_to_his_position_mates_in_proportion():
    guard, wing, big = frozenset({"PG", "G", "UT"}), frozenset({"SF", "F", "UT"}), frozenset({"C", "UT"})
    out = [(9, "Star Guard", 36.0, guard)]
    mates = [(1, 30.0, guard), (2, 10.0, guard), (3, 30.0, wing), (4, 30.0, big), (5, 4.0, guard)]
    (name, mine), = minutes_gained(1, out, mates)
    assert name == "Star Guard" and mine == pytest.approx(0.8 * 36 * 30 / 40)
    assert minutes_gained(3, out, mates) == [] and minutes_gained(4, out, mates) == []
    assert minutes_gained(5, out, mates) == []
    assert minutes_gained(9, out, mates) == []


def test_a_day_lineup_starts_only_who_fits():
    slots = {"C": 1, "UT": 1}
    big = Player(1, "Big", A, frozenset({"C", "UT"}), 40)
    big2 = Player(2, "Big2", A, frozenset({"C", "UT"}), 30)
    guard = Player(3, "Guard", A, frozenset({"UT"}), 20)
    points, started = day_lineup([guard, big2, big], slots)
    assert points == 70 and {p.name for p in started} == {"Big", "Big2"}
    assert day_lineup([big, Player(4, "Out", A, ALL, 0)], slots)[0] == 40


def test_a_streamer_adds_nothing_when_the_lineup_is_already_full():
    full = [pl(i, f"P{i}", A, 30) for i in range(3)]
    stream = pl(9, "Streamer", A, 25)
    before = week_total([Stint(p, 1, 7) for p in full], DAYS, GAMES, SLOTS)
    after = week_total([Stint(p, 1, 7) for p in full + [stream]], DAYS, GAMES, SLOTS)
    assert before == after


def test_never_drops_a_protected_player_and_never_overspends():
    roster = [pl(1, "Star", A, 50), pl(2, "Scrub", A, 5), pl(3, "Bench", A, 4)]
    free = [pl(10, "Hot", B, 30), pl(11, "Warm", B, 25), pl(12, "Cool", B, 20)]
    out = plan_moves(roster, free, DAYS, GAMES, SLOTS, moves_left=2, protected={1})
    assert len(out["moves"]) <= 2 and all(m["drop"] != "Star" for m in out["moves"])
    assert out["after"]["points"] > out["before"]["points"]
    none = plan_moves(roster, free, DAYS, GAMES, SLOTS, moves_left=4, protected={1, 2, 3})
    assert none["moves"] == [] and none["after"] == none["before"]
    spot = plan_moves(roster, free, DAYS, GAMES, SLOTS, moves_left=1, protected={1, 2, 3}, open_spots=1)
    assert spot["moves"][0]["drop"] is None


def test_a_midweek_swap_beats_holding_one_streamer_all_week():
    roster = [pl(1, "A-star", A, 50), pl(2, "A-mid", A, 40), pl(3, "A-low", A, 10)]
    free = [pl(10, "B-guy", B, 30)]
    out = plan_moves(roster, free, DAYS, GAMES, SLOTS, moves_left=4, protected={1, 2})
    first = out["moves"][0]
    assert first["add"] == "B-guy" and first["drop"] == "A-low" and first["day"] == 4


def test_a_streamer_can_be_swapped_out_later():
    games = {A: {1, 2}, B: {3, 4}, 3: {5, 6, 7}}
    roster = [pl(1, "Core", 9, 40)]
    free = [pl(10, "Early", A, 30), pl(11, "Mid", B, 30), pl(12, "Late", 3, 30)]
    out = plan_moves(roster, free, DAYS, games, {"UT": 1}, moves_left=4, protected={1}, open_spots=1)
    dropped = [m["drop"] for m in out["moves"]]
    assert len(out["moves"]) >= 2 and set(dropped) & {"Early", "Mid"}


def test_a_sunday_add_is_credited_for_his_games_next_week():
    games = {A: {7, 8, 9, 10}, B: {7}}
    roster = [pl(1, "Bench", 9, 1)]
    free = [pl(10, "Next-week", A, 30), pl(11, "One-game", B, 30)]
    out = plan_moves(roster, free, [7], games, {"UT": 1}, moves_left=1, protected=set(), next_days=list(range(8, 15)), lookahead=0.5)
    (move,) = out["moves"]
    assert move["add"] == "Next-week" and move["next_week_points"] > 0
    assert out["after"]["next_points"] > out["before"]["next_points"]


def test_dropping_a_good_player_costs_what_he_would_score_next_week():
    games = {A: {1, 2} | set(range(8, 15)), B: {3, 4, 5, 6, 7}}
    roster = [pl(1, "Good", A, 40)]
    free = [pl(10, "Streamer", B, 45)]
    args = (roster, free, DAYS, games, {"UT": 1}, 1, set())
    now = plan_moves(*args, next_days=list(range(8, 15)), lookahead=0.0)
    assert now["moves"] and now["moves"][0]["drop"] == "Good"
    ahead = plan_moves(*args, next_days=list(range(8, 15)), lookahead=1.0)
    assert ahead["moves"] == []


def test_the_last_acquisitions_are_held_for_an_injury_unless_a_move_is_clearly_worth_it():
    roster = [pl(1, "Star", A, 50), pl(2, "Scrub", A, 5), pl(3, "Bench", A, 4)]
    free = [pl(10, "Hot", B, 30), pl(11, "Warm", B, 25), pl(12, "Cool", B, 20)]
    args = (roster, free, DAYS, GAMES, SLOTS, 2, {1})
    assert len(plan_moves(*args)["moves"]) == 2
    held = plan_moves(*args, reserve=1, reserve_gain=10_000)
    assert len(held["moves"]) == 1
    assert len(plan_moves(*args, reserve=1, reserve_gain=1)["moves"]) == 2


def test_each_moves_worth_is_given_the_others_not_in_the_order_made():
    from fantasybot.analysis.streaming import _moves

    w, x, late = pl(1, "W", A, 30), pl(2, "X", B, 31), pl(3, "L", 3, 60)
    games = {A: set(range(1, 7)), B: {1, 2, 3, 4, 5}, 3: {6}}
    stints = [Stint(w, 1, 0, spot=0), Stint(x, 1, 5, True, 0), Stint(late, 6, 6, True, 0)]
    first, second = _moves(stints, list(range(1, 7)), [], games, {"UT": 1})
    assert (first["add"], first["drop"]) == ("X", "W") and (second["add"], second["drop"]) == ("L", "X")
    assert first["points"] == pytest.approx(5) and second["points"] == pytest.approx(60)


def test_a_pair_of_moves_that_only_works_together_is_found():
    games = {1: set(range(1, 7)), 2: {1, 2, 3}, 3: {4, 5, 6}}
    free = [pl(10, "All-week", 1, 20), pl(11, "Early", 2, 30), pl(12, "Late", 3, 31)]
    args = ([], free, [1, 2, 3, 4, 5, 6], games, {"UT": 1}, 2, set())
    wide = plan_moves(*args, open_spots=1)
    greedy = plan_moves(*args, open_spots=1, beam=1)
    assert wide["after"]["points"] == pytest.approx(30 * 3 + 31 * 3)
    assert greedy["after"]["points"] < wide["after"]["points"]


def raw_player(pid, name, team, rate, mins=30, owner=0, status=None, entry=None, droppable=True, slots=(0, 1, 2, 3, 4, 11), log_periods=None, log_mins=None):
    """A player ESPN entry whose every split has the same scoring rate (points per minute) and minutes."""
    split = lambda prefix, games: {"id": f"{prefix}2026", "appliedAverage": rate * mins, "appliedTotal": rate * mins * games,  # noqa: E731
                                   "stats": {"40": mins * games}}
    periods = log_periods or [20 - i for i in range(5)]
    logs = [{"id": f"05{pid}{i}", "statSplitTypeId": 5, "seasonId": 2026, "scoringPeriodId": per, "appliedTotal": rate * mins, "stats": {"40": m}}
            for i, (per, m) in enumerate(zip(periods, log_mins or [mins] * len(periods)))]
    return {"onTeamId": owner, "status": entry or ("ONTEAM" if owner else "FREEAGENT"),
            "player": {"id": pid, "fullName": name, "proTeamId": team, "injuryStatus": status or "ACTIVE", "droppable": droppable, "eligibleSlots": list(slots),
                       "stats": [split("01", 4), split("02", 10), split("00", 30), split("10", 70), *logs]}}


def make_league(droppable=True, scores=(250.0, 80.0), ir_slots=1, hurt_bench=False, matchup=True, bench=0, dated=False, injured=None):
    me = 5
    players = [
        raw_player(1, "Real Star", 1, 1.8, owner=me),
        raw_player(2, "Benchwarmer", 1, 0.3, mins=25, owner=me, droppable=droppable),
        raw_player(3, "Wing Guy", 1, 0.8, owner=me),
        raw_player(4, "Hot Pickup", 2, 1.1),
        raw_player(5, "Cold Pickup", 2, 0.2),
        raw_player(6, "Hurt Star", 2, 1.3, mins=34, owner=9, status="OUT"),
        raw_player(7, "Waiver Guy", 2, 3.0, entry="WAIVERS"),
    ] + [raw_player(100 + i, f"Filler {i}", 3, 0.7 - i * 0.003, owner=9) for i in range(30)]
    if hurt_bench:
        players.append(raw_player(8, "Hurt Bench", 1, 1.0, owner=me, status="OUT"))
    for raw in players:
        if (injured or {}).get(raw["player"]["fullName"]):
            raw["player"]["injuryStatus"] = injured[raw["player"]["fullName"]]
    entries = [{"playerId": 1, "lineupSlotId": 0}, {"playerId": 2, "lineupSlotId": 12}, {"playerId": 3, "lineupSlotId": 1}]
    entries += [{"playerId": 8, "lineupSlotId": 12}] if hurt_bench else []
    rival = [{"playerId": 100 + i, "lineupSlotId": 0 if i < 3 else 12} for i in range(8)]
    data = {
        "scoringPeriodId": 2, "status": {"currentMatchupPeriod": 1},
        "schedule": [{"matchupPeriodId": 1, "home": {"teamId": me, "totalPoints": scores[0]}, "away": {"teamId": 9, "totalPoints": scores[1]}}] if matchup else [],
        "settings": {"scheduleSettings": {"matchupPeriods": {"1": [1]}},
                                     "acquisitionSettings": {"matchupAcquisitionLimit": 4, "waiverHours": 24},
                                     "rosterSettings": {"lineupSlotCounts": {"0": 1, "1": 1, "11": 1, "12": bench, "13": ir_slots}}},
        "teams": [{"id": me, "name": "Cade n em", "roster": {"entries": entries}, "transactionCounter": {"matchupAcquisitionTotals": {"1": 1}}},
                  {"id": 9, "name": "Rival", "roster": {"entries": rival}}],
    }

    def league_get(params, headers=None):
        return {"players": players} if params["view"] == "kona_player_info" else data

    from datetime import datetime
    from zoneinfo import ZoneInfo

    game = lambda d: {"date": int(datetime(2026, 11, 1 + d, 19, 30, tzinfo=ZoneInfo("America/New_York")).timestamp() * 1000)} if dated else {}  # noqa: E731
    return NS(espn_request=NS(league_get=league_get), teams=[NS(team_id=me, team_name="Cade n em")],
              pro_schedule={1: {str(d): [game(d)] for d in (2, 3)}, 2: {str(d): [game(d)] for d in (4, 5, 6, 7)}, 3: {str(d): [game(d)] for d in range(1, 8)}})


@pytest.fixture
def cfg(monkeypatch):
    monkeypatch.setattr("fantasybot.stream._connect", lambda lg: make_league())
    return Config(leagues=[LeagueConfig("Hoops", "espn", "1", sport="nba", season=2026, my_team="cade", undroppable=["wing guy"], keep_top=2)])


def test_a_game_that_is_already_over_today_is_not_a_game_left():
    from fantasybot.stream import _parse, _settle

    over = _parse(raw_player(1, "Played", 1, 1.0, log_periods=[22, 20, 18, 16, 14]), 2026)
    waiting = _parse(raw_player(2, "Waiting", 2, 1.0, log_periods=[20, 18, 16, 14, 12]), 2026)
    finished = _settle([over, waiting], {1: {14, 16, 18, 20, 22}, 2: {12, 14, 16, 18, 20, 22}}, today=22)
    assert finished == {1}


def test_a_player_who_missed_recent_team_games_is_counted_at_his_usual_minutes():
    from fantasybot.stream import _parse, _settle

    games = {1: {10, 16, 17, 18, 19, 20}}
    healthy = _parse(raw_player(1, "Healthy", 1, 1.0, mins=30), 2026)
    hurt = _parse(raw_player(2, "Hurt", 1, 1.0, mins=28.6, log_periods=[20, 19, 16], log_mins=[19, 7, 28]), 2026)
    _settle([healthy, hurt], games)
    assert healthy["mins"] == 30 and healthy["injury_note"] is None
    assert hurt["mins"] == pytest.approx(0.85 * 28.6)
    assert "missed 2 of his last 5 games" in hurt["injury_note"] and "injury" in hurt["injury_note"]
    rested = _parse(raw_player(3, "Rested", 1, 1.0, mins=30, log_periods=[20, 19, 18, 16], log_mins=[30] * 4), 2026)
    _settle([rested], games)
    assert rested["injury_note"] is None and rested["mins"] == 30
    _settle([hurt], {1: {19, 20}})
    assert "missed" not in (hurt["injury_note"] or "")


def test_the_plan_streams_the_hot_free_agent_for_the_games_he_has(cfg):
    plan = streaming_plan(cfg, "Hoops")
    assert plan["acquisitions"] == {"limit": 4, "used": 1, "left": 3}
    assert plan["days_left"] == 6 and plan["first_day"] == 2
    moves = plan["moves"]
    assert moves and moves[0]["add"] == "Hot Pickup" and moves[0]["drop"] == "Benchwarmer" and moves[0]["day"] == 4
    assert all(m["when"] == ("today" if m["day"] == plan["first_day"] else "later") for m in moves)
    assert all(m["add"] != "Cold Pickup" for m in moves)
    protected = {p["name"]: p["protected"] for p in plan["roster"]}
    assert protected["Wing Guy"] == "on your undroppable list" and "top 2" in protected["Real Star"]
    assert all(m["drop"] not in ("Wing Guy", "Real Star") for m in moves)
    assert "Hot Pickup" in format_plan(plan) and "Later this week" in format_plan(plan) and plan["after"]["points"] > plan["before"]["points"]


def test_the_plan_says_how_likely_you_are_to_win_the_week(cfg):
    mu = streaming_plan(cfg, "Hoops")["matchup"]
    assert mu["opponent"] == "Rival" and mu["score"] == {"you": 250.0, "them": 80.0}
    assert 0 < mu["win_chance"]["now"] < 1 and mu["win_chance"]["with_plan"] >= mu["win_chance"]["now"]
    assert "Chance you win" in format_plan(streaming_plan(cfg, "Hoops"))


def test_a_lopsided_week_counts_for_less_and_the_plan_says_so(monkeypatch, cfg):
    close = streaming_plan(cfg, "Hoops")
    assert not close["matchup"]["decided"] and close["matchup"]["this_week_weight"] > 0.5
    assert not any("strong favourite" in n for n in close["notes"])
    monkeypatch.setattr("fantasybot.stream._connect", lambda lg: make_league(scores=(6000.0, 0.0)))
    lopsided = streaming_plan(cfg, "Hoops")
    assert lopsided["matchup"]["decided"] and lopsided["matchup"]["win_chance"]["now"] > 0.99
    assert lopsided["matchup"]["this_week_weight"] == pytest.approx(0.05) and lopsided["lookahead"] == 0.5
    assert any("strong favourite" in n and "wait until Sunday" in n for n in lopsided["notes"])


def test_there_is_no_matchup_to_judge_in_a_week_without_one(monkeypatch, cfg):
    monkeypatch.setattr("fantasybot.stream._connect", lambda lg: make_league(matchup=False))
    plan = streaming_plan(cfg, "Hoops")
    assert plan["matchup"] is None and plan["lookahead"] == 0.5


def test_an_injured_player_is_moved_to_an_open_injured_reserve_spot(monkeypatch, cfg):
    monkeypatch.setattr("fantasybot.stream._connect", lambda lg: make_league(hurt_bench=True))
    plan = streaming_plan(cfg, "Hoops")
    assert [m["name"] for m in plan["ir_moves"]] == ["Hurt Bench"] and "injured reserve" in format_plan(plan)
    assert all(m["drop"] != "Hurt Bench" for m in plan["moves"])
    hurt = next(p for p in plan["roster"] if p["name"] == "Hurt Bench")
    assert "move to injured reserve first" in hurt["notes"]
    monkeypatch.setattr("fantasybot.stream._connect", lambda lg: make_league(hurt_bench=True, ir_slots=0))
    assert streaming_plan(cfg, "Hoops")["ir_moves"] == []


def test_an_add_that_needs_the_spot_an_ir_move_frees_says_so_and_has_a_fallback(monkeypatch, cfg):
    monkeypatch.setattr("fantasybot.stream._connect", lambda lg: make_league(hurt_bench=True, bench=1))
    plan = streaming_plan(cfg, "Hoops")
    (spot,) = [m for m in plan["moves"] if m["drop"] is None]
    assert spot["via_ir"] == ["Hurt Bench"]
    assert all("via_ir" not in m for m in plan["moves"] if m["drop"])
    text = format_plan(plan)
    assert "nobody, once Hurt Bench is on injured reserve" in text and "plan without it" in text
    assert any("injured reserve" in n and "do that first" in n for n in plan["notes"])
    fallback = plan["without_ir"]["moves"]
    assert fallback and all(m["drop"] is not None for m in fallback)


def test_an_add_into_a_really_open_spot_needs_no_ir_move(monkeypatch, cfg):
    monkeypatch.setattr("fantasybot.stream._connect", lambda lg: make_league(bench=1))
    plan = streaming_plan(cfg, "Hoops")
    (spot,) = [m for m in plan["moves"] if m["drop"] is None]
    assert "via_ir" not in spot and plan["without_ir"] is None
    assert "nobody (open spot)" in format_plan(plan)


def test_dropped_players_go_on_waivers_and_moves_lock_at_the_first_game(cfg):
    plan = streaming_plan(cfg, "Hoops")
    assert plan["moves"] and any("24 hours" in n for n in plan["notes"]) and any("first game" in n for n in plan["notes"])


FEED = {"injuries": [{"displayName": "Team", "injuries": [
    {"status": "Day-To-Day", "athlete": {"displayName": "Wing Guy"}, "details": {"returnDate": "2026-11-03", "type": "Illness"}},
    {"status": "Out", "athlete": {"displayName": "Real Star"}, "details": {"returnDate": "2026-12-13", "type": "Hand"}},
    {"status": "Out", "athlete": {"displayName": "No Date Guy"}, "details": {"type": "Knee"}},
    {"status": "Out", "athlete": {}, "details": {"returnDate": "2026-12-01"}},
]}]}


def test_the_injuries_feed_is_read_into_return_dates():
    from fantasybot.stream import _parse_injuries

    got = _parse_injuries(FEED)
    assert got["wingguy"] == {"return": "2026-11-03", "kind": "illness", "status": "Day-To-Day"}
    assert got["realstar"]["return"] == "2026-12-13"
    assert "nodateguy" not in got and len(got) == 2
    assert _parse_injuries({}) == {}


def test_a_calendar_date_becomes_a_scoring_period():
    from fantasybot.stream import _period_of

    schedule = make_league(dated=True).pro_schedule
    assert _period_of(schedule, 2, "2026-11-04") == 3 and _period_of(schedule, 2, "2026-11-02") == 1 and _period_of(schedule, 2, "2026-12-13") == 42
    assert _period_of(make_league(dated=False).pro_schedule, 2, "2026-11-04") is None
    assert _period_of(schedule, 2, "soon") is None


def test_a_player_is_only_counted_from_his_return_day():
    games = {A: set(range(1, 8))}
    out = Player(1, "Out", A, ALL, 30, 30, back_day=4)
    assert week_total([Stint(out, 1, 7)], DAYS, games, {"UT": 1}) == (4 * 30, 4)
    free = [Player(10, "Back-late", A, ALL, 40, 40, back_day=6), pl(11, "Steady", A, 20)]
    plan = plan_moves([pl(1, "Bench", A, 5)], free, DAYS, games, {"UT": 1}, 1, set())
    assert plan["moves"][0]["add"] == "Steady"


def test_a_return_date_replaces_the_blanket_injury_discount(monkeypatch, cfg):
    monkeypatch.setattr("fantasybot.stream._connect", lambda lg: make_league(dated=True, injured={"Wing Guy": "DAY_TO_DAY"}))
    plain = {p["name"]: p for p in streaming_plan(cfg, "Hoops")["roster"]}["Wing Guy"]
    assert plain["value"] == pytest.approx(0.6 * plain["form"], rel=0.01)
    monkeypatch.setattr("fantasybot.stream._injury_feed", lambda: _parse_feed())
    dated = {p["name"]: p for p in streaming_plan(cfg, "Hoops")["roster"]}["Wing Guy"]
    assert dated["value"] == pytest.approx(0.85 * dated["form"], rel=0.01) and dated["games_left"] == 2
    assert any(n.startswith("expected back Tue Nov 3") and "(illness)" in n for n in dated["notes"])


def test_a_player_out_for_weeks_has_no_games_left_this_week(monkeypatch, cfg):
    monkeypatch.setattr("fantasybot.stream._connect", lambda lg: make_league(dated=True, injured={"Real Star": "OUT"}))
    monkeypatch.setattr("fantasybot.stream._injury_feed", lambda: _parse_feed())
    star = {p["name"]: p for p in streaming_plan(cfg, "Hoops")["roster"]}["Real Star"]
    assert star["games_left"] == 0 and any(n.startswith("out until Sun Dec 13 (hand)") for n in star["notes"])


def test_a_feed_that_cannot_be_loaded_falls_back_on_the_status(monkeypatch, cfg):
    monkeypatch.setattr("fantasybot.stream._connect", lambda lg: make_league(dated=True, injured={"Wing Guy": "DAY_TO_DAY"}))
    monkeypatch.setattr("fantasybot.stream._injury_feed", lambda: None)
    plan = streaming_plan(cfg, "Hoops")
    assert any("injury return dates" in n for n in plan["notes"])
    assert {p["name"]: p for p in plan["roster"]}["Wing Guy"]["value"] == pytest.approx(0.6 * 24, rel=0.05)


def _parse_feed():
    from fantasybot.stream import _parse_injuries

    return _parse_injuries(FEED)


def test_a_player_on_waivers_cannot_be_added(cfg):
    plan = streaming_plan(cfg, "Hoops")
    assert all(m["add"] != "Waiver Guy" for m in plan["moves"])
    assert all(p["name"] != "Waiver Guy" for p in plan["best_free_agents"])
    assert [p["name"] for p in plan["on_waivers"]] == ["Waiver Guy"] and "On waivers" in format_plan(plan)


def test_a_player_espn_wont_let_you_drop_is_never_dropped(monkeypatch, cfg):
    monkeypatch.setattr("fantasybot.stream._connect", lambda lg: make_league(droppable=False))
    plan = streaming_plan(cfg, "Hoops")
    assert {p["name"]: p["protected"] for p in plan["roster"]}["Benchwarmer"] == "ESPN won't allow dropping him"
    assert all(m["drop"] != "Benchwarmer" for m in plan["moves"])


def test_a_teammates_absence_is_credited_to_the_players_who_take_his_minutes(cfg):
    plan = streaming_plan(cfg, "Hoops")
    hot = next(p for p in plan["best_free_agents"] if p["name"] == "Hot Pickup")
    assert any("Hurt Star" in n and "min" in n for n in hot["notes"]) and hot["value"] > hot["form"]


def test_the_plan_is_only_for_espn_basketball():
    with pytest.raises(LookupError, match="basketball"):
        streaming_plan(Config(leagues=[LeagueConfig("Football", "espn", "1", sport="nfl", my_team="x")]), "Football")
    with pytest.raises(LookupError, match="my_team"):
        streaming_plan(Config(leagues=[LeagueConfig("Hoops", "espn", "1", sport="nba")]), "Hoops")


def test_a_week_ESPN_does_not_spell_out_runs_as_long_as_the_last_one():
    from fantasybot.stream import _week_days

    played = lambda week, days: {"matchupPeriodId": week, "home": {"pointsByScoringPeriod": {str(d): 1 for d in days}}}  # noqa: E731
    data = {"settings": {"scheduleSettings": {"matchupPeriods": {"3": [14], "4": [21]}}}, "schedule": [played(3, range(14, 21)), played(4, [21, 22])]}
    days, note = _week_days(data, 4)
    assert days == list(range(21, 28)) and "7 days" in note
    data["schedule"] = [played(3, range(14, 21)), {"matchupPeriodId": 4, "home": {}}]
    assert _week_days(data, 4)[0] == list(range(21, 28))
    data["settings"]["scheduleSettings"]["matchupPeriods"]["4"] = [4, 5]
    days, note = _week_days(data, 4)
    assert days == list(range(21, 35)) and "2 weeks" in note


def test_the_week_ends_on_sunday():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from fantasybot.stream import _days_to_sunday

    at = lambda y, m, d: int(datetime(y, m, d, 19, 30, tzinfo=ZoneInfo("America/New_York")).timestamp() * 1000)  # noqa: E731
    schedule = {1: {"21": [{"date": at(2026, 11, 9)}], "25": [{"date": at(2026, 11, 13)}]}}
    assert _days_to_sunday(schedule, 21) == list(range(21, 28))
    assert _days_to_sunday(schedule, 22) == list(range(22, 28))
    assert _days_to_sunday(schedule, 27) == [27]
    assert _days_to_sunday(schedule, 28) == list(range(28, 35))
    assert _days_to_sunday({1: {"21": [{}]}}, 21) is None


def test_an_undroppable_player_on_injured_reserve_is_not_reported_as_missing(monkeypatch, cfg):
    cfg.leagues[0].undroppable = ["wing guy", "hurt bench", "nobody here"]
    league = make_league(hurt_bench=True)
    league.espn_request.league_get({"view": ["mRoster"]})["teams"][0]["roster"]["entries"][-1]["lineupSlotId"] = 13
    monkeypatch.setattr("fantasybot.stream._connect", lambda lg: league)
    assert streaming_plan(cfg, "Hoops")["undroppable_not_found"] == ["nobody here"]


def test_replacement_level_is_what_the_wire_always_has():
    from fantasybot.analysis.streaming import replacement_level

    assert replacement_level([30, 25, 22, 20, 18, 5], 4) == 20
    assert replacement_level([30, 25], 4) == 25 and replacement_level([], 4) == 0
    assert replacement_level([0, -1, 12], 1) == 12


def test_future_weeks_count_less_the_further_out_and_playoff_weeks_more():
    from fantasybot.analysis.streaming import LONG_TERM_DECAY, PLAYOFF_WEIGHT, future_week_weights

    w = future_week_weights(4, 0.5)
    assert w[0] == pytest.approx(0.5 * LONG_TERM_DECAY) and w == sorted(w, reverse=True)
    po = future_week_weights(4, 0.5, playoff_from=2)
    assert po[:2] == w[:2] and po[2] == pytest.approx(w[2] * PLAYOFF_WEIGHT)
    assert future_week_weights(4, 0.5, long_term=0) == [0] * 4 and future_week_weights(0, 0.5) == []


def test_keeper_value_is_only_the_surplus_over_replacement():
    from fantasybot.analysis.streaming import keeper_value, tier

    assert keeper_value(30, 22, [3, 4], [0.5, 0.25]) == pytest.approx(8 * (1.5 + 1.0))
    assert keeper_value(20, 22, [4, 4], [1, 1]) == 0
    assert (tier(30, 22), tier(23, 22), tier(22, 22), tier(15, 22)) == ("core", "bubble", "stream", "stream")


def test_a_core_player_with_a_light_week_is_kept_for_the_rest_of_the_season():
    games = {A: {1}, B: {2, 3, 4, 5, 6, 7}}
    args = ([pl(1, "Core", A, 30)], [pl(10, "Streamer", B, 22)], DAYS, games, {"UT": 1}, 1, set())
    week_only = plan_moves(*args)
    assert week_only["moves"][0]["drop"] == "Core"
    assert plan_moves(*args, keeper={1: 200})["moves"] == []
    cheap = plan_moves(*args, keeper={1: 50})["moves"][0]
    assert cheap["drop"] == "Core" and cheap["long_term_points"] == -50
    assert plan_moves(*args, keeper={1: 50})["after"]["long_term"] == 0


def test_a_breakout_free_agent_beats_an_equal_streamer():
    free = [pl(10, "Streamer", B, 20), pl(11, "Breakout", B, 20)]
    out = plan_moves([pl(1, "Scrub", A, 5)], free, DAYS, GAMES, {"UT": 1}, 1, set(), keeper={11: 40})
    assert out["moves"][0]["add"] == "Breakout" and out["moves"][0]["long_term_points"] == 40
    assert out["after"]["long_term"] == 40 and out["before"]["long_term"] == 0


def test_the_season_runs_week_by_week_to_the_last_matchup():
    from fantasybot.stream import _season_weeks

    data = {"settings": {"scheduleSettings": {"matchupPeriods": {str(i): [i] for i in range(1, 21)}, "matchupPeriodCount": 17}}}
    weeks, playoff = _season_weeks(data, 5, list(range(36, 43)))
    assert len(weeks) == 14 and weeks[0] == list(range(43, 50))
    assert playoff == 11
    live = {str(i): [i] for i in range(1, 19)} | {"19": [19, 20], "20": [21, 22], "21": [23, 24]}
    weeks, playoff = _season_weeks({"settings": {"scheduleSettings": {"matchupPeriods": live, "matchupPeriodCount": 18}}}, 6, list(range(42, 49)))
    assert len(weeks) == 17 and weeks[0] == list(range(49, 56)) and weeks[-1][-1] == 167
    assert playoff == 11
    weeks, playoff = _season_weeks({"settings": {"scheduleSettings": {"matchupPeriods": live, "matchupPeriodCount": 18}}}, 20, list(range(140, 147)))
    assert len(weeks) == 3 and playoff == 0
    assert _season_weeks(data, 20, list(range(141, 148))) == ([], None)


def test_an_injured_players_future_games_start_when_he_is_back():
    from fantasybot.stream import _future_games

    weeks = [[8, 9, 10], [11, 12, 13]]
    games = {1: set(range(1, 20))}
    assert _future_games(Player(1, "Fine", 1, ALL, 20), None, False, weeks, games) == [3, 3]
    assert _future_games(Player(1, "Back day 12", 1, ALL, 0, back_day=12), "OUT", True, weeks, games) == [0, 2]
    assert _future_games(Player(1, "Out, no date", 1, ALL, 0), "OUT", False, weeks, games) == [1.5, 3]


def _long_season(league, weeks=10, regular=8, season_limit=None, season_used=0):
    """The stand-in league with a season that runs `weeks` matchups (weekly), and games every day all season."""
    data = league.espn_request.league_get({"view": "mSettings"})
    league.espn_request.league_get({"view": "kona_player_info"})["players"].extend(raw_player(200 + i, f"Wire {i}", 3, 0.5) for i in range(4))
    data["settings"]["scheduleSettings"] = {"matchupPeriods": {str(i): [i] for i in range(1, weeks + 1)}, "matchupPeriodCount": regular}
    if season_limit is not None:
        data["settings"]["acquisitionSettings"]["acquisitionLimit"] = season_limit
        data["teams"][0]["transactionCounter"]["acquisitions"] = season_used
    for team in league.pro_schedule.values():
        team.update({str(d): [{}] for d in range(8, 7 * weeks + 1)})
    return league


def test_the_plan_sorts_the_roster_into_core_and_stream_spots(monkeypatch, cfg):
    monkeypatch.setattr("fantasybot.stream._connect", lambda lg: _long_season(make_league()))
    cfg.leagues[0].long_term = 1.0
    plan = streaming_plan(cfg, "Hoops")
    lt = plan["long_term"]
    assert lt["weeks_after_next"] == 8 and lt["playoff_weeks"] == 2 and lt["season_acquisitions_left"] is None
    roles = {r["name"]: (r["tier"], r["keeper"]) for r in plan["roster"]}
    assert roles["Real Star"][0] == "core" and roles["Real Star"][1] > 0
    assert roles["Benchwarmer"] == ("stream", 0)
    assert roles["Wing Guy"][0] == "core"
    assert lt["replacement"] == 15 and [p["name"] for p in plan["keepers_available"]] == ["Hot Pickup"]
    text = format_plan(plan)
    assert "Replacement level" in text and "Stream spots, churn these every week: Benchwarmer" in text


def test_the_long_term_is_off_by_default_but_the_roles_still_show(monkeypatch, cfg):
    monkeypatch.setattr("fantasybot.stream._connect", lambda lg: _long_season(make_league()))
    plan = streaming_plan(cfg, "Hoops")
    assert all(r["keeper"] == 0 for r in plan["roster"]) and plan["long_term"]["weight"] == 0
    assert {r["name"]: r["tier"] for r in plan["roster"]}["Benchwarmer"] == "stream"
    assert [p["name"] for p in plan["keepers_available"]] == ["Hot Pickup"]


def test_a_season_acquisition_cap_is_respected_and_paced(monkeypatch, cfg):
    monkeypatch.setattr("fantasybot.stream._connect", lambda lg: _long_season(make_league(), season_limit=12, season_used=10))
    plan = streaming_plan(cfg, "Hoops")
    assert plan["long_term"]["season_acquisitions_left"] == 2
    cost = plan["long_term"]["acquisition_cost"]
    assert cost == pytest.approx(2 * 15 * (1 - 2 / 40))
    assert [m["add"] for m in plan["moves"]] == ["Hot Pickup"]
    assert any("acquisitions left for the season" in n for n in plan["notes"])


def test_a_move_must_beat_what_an_acquisition_is_worth_later():
    from fantasybot.analysis.streaming import acquisition_cost

    assert acquisition_cost(15, None, 10, 4) == 0 and acquisition_cost(15, 40, 10, 4) == 0
    assert acquisition_cost(15, 20, 10, 4) == pytest.approx(15)
    args = ([pl(1, "Scrub", A, 10)], [pl(10, "Streamer", B, 14)], DAYS, GAMES, {"UT": 1}, 1, set())
    assert plan_moves(*args)["moves"][0]["points"] == 56
    assert plan_moves(*args, move_cost=50)["moves"] and plan_moves(*args, move_cost=60)["moves"] == []


def test_a_held_player_has_to_beat_what_a_streamed_spot_plays():
    from fantasybot.analysis.streaming import keeper_value, stream_games

    assert stream_games([2, 3, 3, 3, 4, 4, 4, 4, 4, 5, 3]) == 4
    assert stream_games([]) == 0
    assert keeper_value(22, 20, [3, 3], [1, 1]) > 0
    assert keeper_value(22, 20, [3, 3], [1, 1], streamed=[4, 4]) == 0
    assert keeper_value(30, 20, [3, 4], [1, 1], streamed=[4, 4]) == pytest.approx((90 - 80) + (120 - 80))


def test_a_two_week_playoff_matchup_is_read_by_its_weeks():
    from fantasybot.stream import _matchup_weeks

    data = {"settings": {"scheduleSettings": {"matchupPeriods": {"6": [6], "19": [19, 20]}}}}
    assert _matchup_weeks(data, 6, 6) == (6, 6)
    assert _matchup_weeks(data, 19, 19) == (19, 20)
    assert _matchup_weeks(data, 19, 20) == (20, 20)
    assert _matchup_weeks(data, 19, None) == (19, 20)


def test_the_fantasy_week_is_counted_from_the_seasons_first_day():
    from datetime import datetime, timezone

    from fantasybot.stream import _week_number

    tuesday = int(datetime(2026, 10, 20, 19, tzinfo=timezone.utc).timestamp() * 1000)
    schedule = {1: {"1": [{"date": tuesday}]}}
    assert [_week_number(schedule, d) for d in (1, 6, 7, 40, 41, 42)] == [1, 1, 2, 6, 6, 7]


def test_a_teammate_still_out_next_week_keeps_his_minutes_going_to_the_others():
    from fantasybot.stream import _players

    def row(pid, name, status=None, back=None, mins=30.0):
        return {"id": pid, "name": name, "team": 1, "slots": frozenset({"G", "UT"}), "status": status, "back": back, "mins": mins,
                "season_mpg": mins, "rate": 1.0, "injury_note": None, "return_note": None, "points_logs": []}

    long_out = [row(1, "Star", "OUT", back=60), row(2, "Mate", mins=20.0)]
    short_out = [row(1, "Star", "OUT", back=45), row(2, "Mate", mins=20.0)]
    assert _players(long_out, 40, 45)[2].next_value > 20.0
    assert _players(short_out, 40, 45)[2].next_value == 20.0
    assert _players(short_out, 40, 45)[2].value > 20.0


def test_only_as_many_stream_spots_as_acquisitions_a_week():
    from fantasybot.analysis.streaming import roles

    ppg = {1: 46.1, 2: 38.8, 3: 34.6, 4: 33.9, 5: 33.0, 6: 32.3, 7: 31.9, 8: 31.4, 9: 31.1, 10: 29.8, 11: 24.1, 12: 28.0}
    out = roles(ppg, 29.6, 34.7, 4, protected={6, 12})
    assert [pid for pid, r in out.items() if r == "core"] == [1, 2, 3, 4, 5]
    assert sorted(pid for pid, r in out.items() if r == "stream") == [8, 9, 10, 11]
    assert out[6] == out[7] == "bubble" and out[12] == "bubble"


def test_a_lopsided_week_is_described_the_right_way_round():
    from fantasybot.stream import lopsided_note
    assert lopsided_note(0.97, 0.1).startswith("You're a strong favourite this week (97% to win)")
    assert lopsided_note(0.01, 0.1).startswith("You're a long shot this week (1% to win)")


def test_an_undroppable_name_protects_only_that_player():
    from types import SimpleNamespace as P
    from fantasybot.stream import _named
    roster = [P(name=n) for n in ("Jalen Brunson", "Jaylen Brown", "Dillon Brooks", "Victor Wembanyama")]
    assert _named("Jalen Green", roster) == [] and _named("Jaylen Wells", roster) == []
    assert [p.name for p in _named("jaylen brown", roster)] == ["Jaylen Brown"]
    assert [p.name for p in _named("Wembanyama", roster)] == ["Victor Wembanyama"]
