"""Season Wrapped names the bot's own bracket results: the champion when the platform has none, and the Toilet Bowl's last place."""

from types import SimpleNamespace

from fantasybot.models import LeagueInfo, Matchup, PlayerLine, Side, Team
from fantasybot.wrapped import wrapped_facts
from fantasybot.writer.tables import render_tables

# Week 1 sets the seeds: t1 and t2 make the playoffs, t4 is the worst (L1). Week 2 is the final and the Toilet Bowl final:
# Team 2 beats Team 1, and Team 3 loses to Team 4, so Team 3 finishes last.
SCORES = {1: [("t1", 150, "t4", 80), ("t2", 140, "t3", 90)], 2: [("t1", 100, "t2", 120), ("t4", 110, "t3", 90)]}


def side(team, score):
    return Side(team, score, lineup=[PlayerLine(f"P{team}", "WR", "KC", score, 10.0, None, True)])


def provider(champion=None):
    info = LeagueInfo(name="Test", platform="espn", sport="nfl", season=2026, current_week=2, reg_season_weeks=1, playoff_teams=2,
                      starter_slots=1, final_week=2)
    games = {w: [Matchup(w, side(a, sa), side(b, sb), is_playoff=w > 1) for a, sa, b, sb in rows] for w, rows in SCORES.items()}
    teams = [Team(id=f"t{i}", name=f"Team {i}", owner="") for i in range(1, 5)]
    return SimpleNamespace(
        info=lambda: info, teams=lambda: teams, schedule=lambda: games[1], matchups=lambda w: games.get(w, []),
        lineups=lambda w: {s.team_id: s for m in games.get(w, []) for s in m.sides}, transactions=lambda w: [],
        champion=lambda: champion, draft=lambda: None)


def test_wrapped_crowns_the_bracket_champion_and_names_last_place():
    league = wrapped_facts(provider(), losers=True)["league"]
    assert league["champion"] == "Team 2" and league["last_place"] == "Team 3"


def test_the_platform_champion_wins_and_no_toilet_bowl_means_no_last_place():
    league = wrapped_facts(provider(champion="t1"))["league"]
    assert league["champion"] == "Team 1" and league["last_place"] is None


def test_a_dynasty_wrapped_carries_the_final_rookie_draft_order():
    facts = wrapped_facts(provider(), draft_lottery=True)
    order = facts["rookie_draft_order"]
    assert order["champion"] == "Team 2" and order["champion_pick"] == 4
    out = render_tables("# Wrapped", facts)
    assert "## 📊 Final Standings" in out and "## 🎟️ Rookie Draft Order" in out and "Team 2" in out.split("Rookie Draft Order")[1]


def test_the_template_wrapped_names_last_place_and_has_no_empty_power_column():
    from fantasybot.writer.fallback import write_fallback

    facts = wrapped_facts(provider(), losers=True)
    out = render_tables(write_fallback(facts), facts)
    assert "🏆 Champion: **Team 2**" in out and "🚽 Last place: **Team 3**" in out
    assert "Pwr" not in out


def test_the_fact_checker_reads_wrapped_luck():
    from fantasybot.writer.checks import unsupported_claims

    facts = wrapped_facts(provider(), losers=True)
    luckiest = facts["luck"][0]["team"]
    other = next(r["team"] for r in facts["luck"] if r["team"] != luckiest)
    assert unsupported_claims(f"{luckiest} was the luckiest team all year.", facts) == []
    assert any("luckiest team, not" in w for w in unsupported_claims(f"{other} was the luckiest team all year.", facts))
