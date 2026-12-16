"""From the last regular-season week on, the football posts follow the brackets, not the platform's own matchups."""

from types import SimpleNamespace

from fantasybot.config import Config, LeagueConfig
from fantasybot.models import Team
from fantasybot.postseason import rookie_draft_order
from fantasybot.report import build_facts
from fantasybot.writer.tables import render_tables


def test_the_playoff_preview_has_only_the_bracket_game_and_title_odds(sleeper):
    # The fake league: 4 teams, 2 make the playoffs (Team 1 and Team 3 at 2-1), regular season weeks 1-5, the final in week 6.
    f = build_facts(sleeper, "preview", 6)
    assert f["league"]["is_playoffs"]
    assert [(g["round"], g["home"]["team"], g["away"]["team"]) for g in f["matchups"]] == [("Championship", "Team 1", "Team 3")]
    assert f["matchups"][0]["seeds"] == {"Team 1": "1", "Team 3": "2"}
    assert {r["team"] for r in f["bracket"]["title_odds_pct"]} == {"Team 1", "Team 3"}
    assert "losers_bracket" not in f and "rookie_draft_order" not in f


def test_the_last_regular_season_recap_sets_up_the_bracket_and_the_draft(sleeper):
    lg = LeagueConfig(name="Test League", platform="sleeper", league_id="111", losers_bracket=True, draft_lottery=True)
    f = build_facts(sleeper, "recap", 5, dynasty=True, league=lg)
    assert not f["league"]["is_playoffs"]
    assert [(g["round"], g["home"]["team"], g["away"]["team"]) for g in f["next_week_matchups"]] == [
        ("Championship", "Team 1", "Team 3"), ("Toilet Bowl final", "Team 4", "Team 2")]
    assert f["rookie_draft_order"]["lottery_picks"] == "1-2"
    assert [p["team"] for p in f["rookie_draft_order"]["playoff_order"]] == ["Team 3", "Team 1"]
    assert "champion" not in f["rookie_draft_order"]


def test_lottery_for_the_top_picks_then_the_playoff_teams_by_worst_record_and_the_champion_last():
    final = [Team(id=str(i), name=f"T{i}", owner="", wins=12 - i, losses=i) for i in range(1, 11)]
    before = rookie_draft_order(final, 6, None)
    assert before["lottery_picks"] == "1-4" and [t["team"] for t in before["lottery_teams"]] == ["T7", "T8", "T9", "T10"]
    assert [p["team"] for p in before["playoff_order"]] == ["T6", "T5", "T4", "T3", "T2", "T1"]
    assert all("pick" not in p for p in before["playoff_order"]) and before["champion_pick"] == 10
    after = rookie_draft_order(final, 6, "3")
    assert after["champion"] == "T3" and after["champion_pick"] == 10
    assert [(p["pick"], p["team"]) for p in after["playoff_order"]] == [(5, "T6"), (6, "T5"), (7, "T4"), (8, "T2"), (9, "T1")]
    table = render_tables("{{DRAFT_TABLE}}", {"report": "recap", "rookie_draft_order": after})
    assert " 8 T2" in table and "Pick 10 · the champion\n10 T3" in table


def test_a_playoff_post_shows_the_bracket_instead_of_the_frozen_standings():
    facts = {"report": "recap", "league": {"is_playoffs": True}, "standings": [{"rank": 1, "team": "A", "record": "10-4"}],
             "games": [{"round": "Semifinals", "home": {"team": "A", "score": 120.0}, "away": {"team": "B", "score": 100.0}, "winner": "A"}],
             "bracket": {"games": [{"round": 1, "week": 15, "teams": [{"seed": "1", "team": "A"}, {"seed": "4", "team": "B"}]}],
                         "round_one_byes": []}}
    out = render_tables("# Recap\n\n{{SCOREBOARD_TABLE}}", facts)
    assert "Semifinals\nA" in out and "## 🏆 The Bracket" in out and "Standings" not in out


def test_the_playoff_rules_reach_the_writer_only_when_there_is_a_bracket(tmp_path):
    from pathlib import Path
    cfg = Config(leagues=[], prompt_dir=str(Path(__file__).parents[1] / "prompts"))
    lg = SimpleNamespace(prompts={}, sport="nfl")
    assert "## Playoffs" in cfg.prompt_for(lg, "recap", False, {"bracket": {}})
    assert "## Playoffs" not in cfg.prompt_for(lg, "recap", False, {"standings": []})
    assert "## Playoffs" not in cfg.prompt_for(lg, "gameday", False, {"bracket": {}})


def test_a_post_about_a_week_never_sees_a_later_weeks_scores():
    from fantasybot.models import LeagueInfo, Side
    from fantasybot.postseason import bracket_scores

    info = LeagueInfo(name="L", platform="espn", sport="nfl", season=2025, current_week=17, reg_season_weeks=14, playoff_teams=6, final_week=17)
    provider = SimpleNamespace(lineups=lambda w: {"a": Side("a", score=100.0 + w)})
    scores, over = bracket_scores(provider, info, through=15)
    assert scores == {(15, "a"): 115.0} and over == {15}


def test_the_draft_order_section_is_required_only_when_it_is_set_and_when_it_is_final():
    order = {"lottery_picks": "1-2", "lottery_teams": [], "playoff_picks": "3-3", "playoff_order": [], "champion_pick": 4}
    def post(playoffs, final):
        facts = {"report": "recap", "league": {"is_playoffs": playoffs}, "standings": [],
                 "rookie_draft_order": {**order, **({"champion": "A"} if final else {})}}
        return render_tables("# Recap", facts)
    assert "Draft Order" in post(False, False)
    assert "Draft Order" not in post(True, False)
    assert "Draft Order" in post(True, True)
    facts = {"report": "recap", "league": {"is_playoffs": True}, "rookie_draft_order": order}
    assert "Lottery" in render_tables("# Recap\n{{DRAFT_TABLE}}", facts)
    assert "order drawn later" in render_tables("# Recap\n{{DRAFT_TABLE}}", facts)
