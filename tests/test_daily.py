from datetime import datetime
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import pytest

from fantasybot.analysis import title_race as tr
from fantasybot.config import Config, LeagueConfig
from fantasybot.daily import _week_span, briefing, format_briefing


# --- the title race ----------------------------------------------------------------------------------

def test_the_bracket_keeps_the_top_two_seeds_apart_and_gives_byes():
    assert tr.bracket_order(8) == [1, 8, 4, 5, 2, 7, 3, 6]
    met = []

    def play(a, b, r):
        met.append((r, *sorted((a, b))))
        return min(a, b)  # the better seed (a lower number) always wins

    assert tr.play_bracket([1, 2, 3, 4, 5, 6], 3, play) == 1
    assert sorted(m for m in met if m[0] == 0) == [(0, 3, 6), (0, 4, 5)]  # seeds 1 and 2 have byes
    assert (1, 1, 4) in met and (1, 2, 3) in met and (2, 1, 2) in met
    met.clear()
    assert tr.play_bracket([1, 2, 3, 4, 5, 6], 3, lambda a, b, r: max(a, b), reseed=True) == 6
    assert tr.play_bracket([1, 2, 3, 4, 5, 6], 3, play, reseed=True) == 1


def _season(strong=1600.0):
    def team(tid, level, wins=2):
        return tr.Team(tid, f"T{tid}", wins, 2000.0, {w: level for w in (3, 4, 5)}, [level * 2, level * 2])
    teams = {1: team(1, strong), 2: team(2, 1300), 3: team(3, 1300), 4: team(4, 1300)}
    schedule = [(3, 1, 2), (3, 3, 4), (4, 1, 3), (4, 2, 4), (5, 1, 4), (5, 2, 3)]
    return tr.Season(teams, schedule, playoff_teams=4)


def test_a_much_better_team_wins_the_league_most_often():
    odds = tr.simulate(_season(), n=3000)
    assert sum(o.title for o in odds.values()) == pytest.approx(1.0)
    assert odds[1].title > 0.6 and odds[1].playoffs == 1.0  # four teams, four playoff spots
    assert tr.simulate(_season(), n=3000) == odds  # the same seed plays the same seasons
    even = tr.simulate(_season(1300), n=3000)
    assert all(0.15 < o.title < 0.35 for o in even.values())


def test_stars_are_worth_more_than_their_points_to_other_managers():
    assert tr.perceived(50) > 2 * tr.perceived(35)
    assert tr.perceived(45, out_days=14) == pytest.approx(tr.INJURED_DISCOUNT * tr.perceived(45))
    assert tr.perceived(15) == 0
    mine = {1: (36, 0), 2: (35, 0), 3: (34, 0), 4: (25, 0)}
    found = tr.offers(mine, {9: {50: (45, 0), 51: (30, 0)}}, min_star=40)
    assert found and all(o.get == 50 for o in found)  # 30 a game isn't a star
    for o in found:
        v = sum(tr.perceived(*mine[p]) for p in o.give)
        assert tr.FAIR_LOW * tr.perceived(45) <= v <= tr.FAIR_HIGH * tr.perceived(45)
    assert all(len(o.give) == 3 for o in found)  # no two of these add up to a 45 in a non-streamer's eyes


def test_calibration_and_what_an_acquisition_is_worth():
    actual = {1: [800, 900], 2: [850, 750], 3: [1200, 1300]}
    model = {1: 1000, 2: 1000, 3: 1000}
    assert tr.calibrate(actual, model, streams={3}) == pytest.approx(0.825)  # the streamer's scores don't count
    assert tr.calibrate({}, model, set()) == tr.DEFAULT_RATIO
    assert tr.acquisition_worth([1200, 1300], 1000, 4) == pytest.approx(62.5)
    assert tr.acquisition_worth([900], 1000, 4) == 0  # his moves don't show in his scores
    assert tr.acquisition_worth([2000], 1000, 1) == tr.MAX_PER_ACQUISITION
    assert tr.acquisition_worth([], 1000, 3) == tr.PER_ACQUISITION


def test_fantasy_weeks_run_monday_to_sunday_from_the_first_day():
    assert _week_span(1, 1) == [1, 2, 3, 4, 5, 6]  # the live league: day 1 is a Tuesday
    assert _week_span(6, 1) == list(range(35, 42))  # days 40 and 41 (Sat, Sun) end week 6
    assert _week_span(2, 0) == list(range(8, 15))


# --- the briefing, on a small league ---------------------------------------------------------------------

def raw(pid, name, team, rate, owner=0, mins=30, status=None, played=True):
    split = lambda prefix, games: {"id": f"{prefix}2026", "appliedAverage": rate * mins, "appliedTotal": rate * mins * games,  # noqa: E731
                                   "stats": {"40": mins * games}}
    stats = [split("10", 70)] + ([split("01", 4), split("02", 10), split("00", 30)] if played else [])
    stats += [{"id": f"05{pid}{i}", "statSplitTypeId": 5, "seasonId": 2026, "scoringPeriodId": 9 - i, "appliedTotal": rate * mins, "stats": {"40": mins}}
              for i in range(5)] if played and not status else []
    return {"onTeamId": owner, "status": "ONTEAM" if owner else "FREEAGENT",
            "player": {"id": pid, "fullName": name, "proTeamId": team, "injuryStatus": status or "ACTIVE", "droppable": True,
                       "eligibleSlots": [0, 1, 2, 3, 4, 11], "stats": stats}}


def league():
    """Four teams, three regular-season weeks (now week 2, day 10), a two-team final in week 4. Everyone plays every day."""
    teams = {1: "Cade n em", 2: "Rival", 3: "Middling", 4: "Sleepy"}
    players = []
    for tid in teams:
        for i in range(4):
            rate = {2: 1.2}.get(tid, 1.0) if i else (1.7 if tid == 2 else 1.1)
            players.append(raw(tid * 10 + i, f"P{tid}{i}", tid, rate, owner=tid))
    players += [raw(90 + i, f"Wire {i}", 1 + i % 4, 0.9) for i in range(5)]
    players.append(raw(99, "Hurt Star", 2, 1.6, status="OUT", played=False))
    entries = lambda tid: [{"playerId": tid * 10 + i, "lineupSlotId": 0 if i < 2 else 12} for i in range(4)]  # noqa: E731
    counter = {1: {"acquisitions": 6, "matchupAcquisitionTotals": {"2": 1}}, 2: {"acquisitions": 1}, 3: {"acquisitions": 1}, 4: {"acquisitions": 0, "trades": 0}}
    schedule = []
    for week, pairs in {1: [(1, 2), (3, 4)], 2: [(1, 3), (2, 4)], 3: [(1, 4), (2, 3)]}.items():
        for h, a in pairs:
            pts = (1000.0, 900.0) if week == 1 else (400.0, 380.0) if week == 2 else (0.0, 0.0)
            schedule.append({"matchupPeriodId": week, "home": {"teamId": h, "totalPoints": pts[0]}, "away": {"teamId": a, "totalPoints": pts[1]}})
    data = {
        "scoringPeriodId": 10, "status": {"currentMatchupPeriod": 2}, "schedule": schedule,
        "settings": {"scheduleSettings": {"matchupPeriods": {"1": [1], "2": [2], "3": [3], "4": [4]}, "matchupPeriodCount": 3, "playoffTeamCount": 2},
                     "acquisitionSettings": {"matchupAcquisitionLimit": 4, "acquisitionLimit": -1, "waiverHours": 24},
                     "rosterSettings": {"lineupSlotCounts": {"0": 1, "1": 1, "11": 2, "12": 2, "13": 1}}},
        "teams": [{"id": tid, "name": name, "roster": {"entries": entries(tid)}, "transactionCounter": counter[tid],
                   "record": {"overall": {"wins": 1 if tid in (1, 3) else 0, "losses": 0 if tid in (1, 3) else 1, "ties": 0, "pointsFor": 1400.0}}}
                  for tid, name in teams.items()],
    }

    def league_get(params, headers=None):
        return {"players": players} if params["view"] == "kona_player_info" else data

    game = lambda d: {"date": int(datetime(2026, 11, 1 + d, 19, 30, tzinfo=ZoneInfo("America/New_York")).timestamp() * 1000)}  # noqa: E731  day 1 = Mon Nov 2
    return NS(espn_request=NS(league_get=league_get), teams=[NS(team_id=t, team_name=n) for t, n in teams.items()],
              pro_schedule={t: {str(d): [game(d)] for d in range(1, 29)} for t in (1, 2, 3, 4)})


@pytest.fixture
def hoops(monkeypatch):
    monkeypatch.setattr("fantasybot.stream._connect", lambda lg: league())
    return Config(leagues=[LeagueConfig("Hoops", "espn", "1", sport="nba", season=2026, my_team="cade", undroppable=["Nobody Here"])])


def test_the_briefing_has_the_plan_the_odds_and_what_to_watch(hoops):
    b = briefing(hoops, "Hoops", sims=1500)
    assert b["streaming"]["team"] == "cade" and b["team"] == "Cade n em"
    assert sum(o["title"] for o in b["odds"]) == pytest.approx(1.0, abs=0.005)
    favourite = b["odds"][0]
    assert favourite["team"] == "Rival"  # the star-heavy roster
    assert isinstance(b["trades"], list) and b["inactive_managers"] == ["Sleepy"]  # no moves all season: not asked
    assert all(t["partner"] != "Sleepy" for t in b["trades"])
    assert [p["name"] for p in b["stash"]["players"]] == ["Hurt Star"] and b["stash"]["players"][0]["projection_only"]
    assert b["stash"]["ir_spots_free"] == 1
    assert any("Nobody Here" in h for h in b["hygiene"])
    assert [r["round"] for r in b["playoff_schedule"]] == [1] and b["playoff_schedule"][0]["days"] == [22, 28]
    text = format_briefing(b)
    assert "The title race" in text and "Worth stashing" in text and "Hurt Star" in text
    assert "Not asked" in text and "Sleepy" in text


def test_the_trade_search_can_be_skipped(hoops):
    b = briefing(hoops, "Hoops", trades=False, sims=500)
    assert "trades" not in b and b["odds"]


def test_how_likely_the_other_side_is_to_say_yes():
    from fantasybot.daily import _acceptance

    def deal(get, give, title, points, perceived=1.2):
        return {"their_side": {"espn_avg_get": get, "espn_avg_give": give, "perceived": perceived, "title": title, "points": points}}

    assert _acceptance(deal(40, [30, 29, 30], [0.004, 0.006], 300)).startswith("likely")
    assert _acceptance(deal(51, [30, 28, 25], [0.20, 0.18], -120)).startswith("possible")
    assert _acceptance(deal(50, [32, 30], [0.05, 0.06], 50)).startswith("a hard sell")
    assert _acceptance(deal(50, [32, 30], [0.20, 0.17], -200, perceived=0.9)).startswith("unlikely")
