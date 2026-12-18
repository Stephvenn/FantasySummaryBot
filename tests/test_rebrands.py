from types import SimpleNamespace

import fantasybot.__main__ as cli
from fantasybot.analysis.rebrands import rebrands


def _table(*teams):
    return [{"rank": i, "team": t, "owner": f"owner{i}", "record": "7-6"} for i, t in enumerate(teams, 1)]


def test_a_rename_is_found_by_owner_and_placed_by_rank():
    before = _table("Hawk Tua", "Mid", "St. Brown Town ", "Low", "ThugJug", "Last")
    now = _table("VENGEANCE", "Mid", "st. brown  town", "Low", "ThugJug", "Witness Protection")
    found = rebrands(now, before)
    assert [(r["old_name"], r["new_name"], r["standing"]) for r in found] == [
        ("Hawk Tua", "VENGEANCE", "top of the league"), ("Last", "Witness Protection", "bottom of the league")]
    assert rebrands(_table("A", "New", "C"), _table("A", "B", "C"))[0]["standing"] == "middle of the pack"


def test_each_rename_is_announced_once_against_the_last_posted_weekly_post():
    def rec(report, week, table, posted=True):
        return {"report": report, "week": week, "posted_at": "x" if posted else None, "facts": {"standings": table}}

    old, new = _table("A", "Old"), _table("A", "New")
    records = [rec("recap", 13, old), rec("gameday", 14, old), rec("preview", 14, old, posted=False)]
    store = SimpleNamespace(records=lambda league, season: records)
    assert cli.renamed_since_last_post({"standings": new}, store, "L", 2026, "preview", 14)[0]["new_name"] == "New"
    records.append(rec("preview", 14, new))
    assert cli.renamed_since_last_post({"standings": new}, store, "L", 2026, "recap", 14) == []
