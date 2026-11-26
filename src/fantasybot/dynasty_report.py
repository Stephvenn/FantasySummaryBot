"""Dynasty data shared by the monthly Dynasty Outlook, the recap's dynasty note, and the trade tool."""

from __future__ import annotations

import re

from .analysis.dynasty import TeamAssets, build_assets, league_notes, outlook
from .models import LeagueInfo, Team
from .providers.base import Provider
from .report_common import league_facts
from .season import as_of, ordered, finished_weeks
from .analysis.names import player_key
from .model.project import projections
from .model.value import roster_counts
from .values import load_values


def dynasty_assets(
    provider: Provider, dynasty: bool | None = None, source: str = "fantasycalc"
) -> tuple[LeagueInfo, dict[str, Team], dict[str, TeamAssets]]:
    """Every team's players and future picks with values (shared with the trade tool), from the
    market (FantasyCalc) or our model (`source`). Redraft leagues (`dynasty` False) get
    this-season values instead of dynasty values."""
    info = provider.info()
    dynasty = info.dynasty if dynasty is None else dynasty
    schedule = provider.schedule()
    through = max(finished_weeks(schedule, info.current_week), default=0)
    teams = {t.id: t for t in as_of(provider.teams(), schedule, min(through, info.reg_season_weeks), info.median_wins)}
    # Next year's pick lands early for a bad team; before any games, every team is unknown.
    rank = {t.id: i for i, t in enumerate(ordered(list(teams.values())), 1)} if through else {}
    rosters = provider.rosters()
    book = load_values(info, len(teams), provider.cache, dynasty=dynasty, source=source, rostered=roster_counts(rosters))
    assets = build_assets(teams, rosters, provider.future_picks(), book, rank, next_draft=info.season + 1)
    return info, teams, assets


HIDDEN_VALUE_KEYS = ("player_value", "pick_value", "future_value", "win_now_value", "young_value", "aging_value",
                     "value_trend_30d", "position_value", "value_in_3_years")
PUBLIC_NOTE = ("Player values are deliberately not included: never quote a player's value or trade value. "
               "Talk about ranks, 0-100 scores, ages and whether players or rosters are trending up or down. "
               "future_score/win_now_score are 0-100 vs the league's best team.")


def _trend(n: float) -> str:
    return "trending up" if n > 0 else "trending down" if n < 0 else "steady"


def _plain(label: str) -> str:
    """'Name (POS, 25), 1234' or 'Pick: 800' without the number after the label."""
    return re.sub(r"[,:]\s*\+?-?\d+$", "", re.sub(r", value \d+$", "", label))


def public_outlook(rows: list[dict]) -> list[dict]:
    """The team outlook without any value numbers, for posts the whole league reads."""
    out = []
    for r in rows:
        d = {k: v for k, v in r.items() if k not in HIDDEN_VALUE_KEYS}
        d["roster_trend_30d"] = _trend(r.get("value_trend_30d", 0))
        d["pick_count"] = len(r.get("picks", []))
        d["top_assets"] = [re.sub(r", \d+\)$", ")", a) for a in r.get("top_assets", [])]
        d["picks"] = [_plain(x) for x in r.get("picks", [])]
        out.append(d)
    return out


def public_notes(notes: dict, assets=None) -> dict:
    """League notes with trends in words instead of value numbers."""
    out = {k: [_plain(x) for x in v] for k, v in notes.items() if k in ("top_young_players",)}
    for k, word in (("value_risers_30d", "trending up"), ("value_fallers_30d", "trending down")):
        if notes.get(k):
            out[k.replace("value_", "")] = [f"{_plain(x)}, {word}" for x in notes[k]]
    if notes.get("most_draft_capital"):
        out["most_draft_capital"] = [x.split(":")[0] for x in notes["most_draft_capital"]]
    return out


def dynasty_facts(provider: Provider, week: int, source: str = "fantasycalc") -> dict:
    info, teams, assets = dynasty_assets(provider, dynasty=True, source=source)
    return {
        "report": "dynasty",
        "league": league_facts(info, week=week, teams=len(teams), superflex=info.superflex, ppr=info.ppr),
        "values_note": PUBLIC_NOTE,
        "outlook": public_outlook(outlook(assets, info.starter_slots)),
        "league_notes": public_notes(league_notes(assets)),
    }


def add_dynasty_watch(provider: Provider, facts: dict, source: str = "fantasycalc") -> None:
    """A couple of value movers for the weekly recap; never fails the recap."""
    try:
        notes = league_notes(dynasty_assets(provider, dynasty=True, source=source)[2], top=3)
    except Exception:
        return
    facts["dynasty_watch"] = public_notes(notes)


MINOR = ("D/ST", "DST", " Defense")  # defense and kicker shuffles are noise in a roster-moves section
NFL_NICKNAMES = ("Cardinals", "Falcons", "Ravens", "Bills", "Panthers", "Bears", "Bengals", "Browns", "Cowboys", "Broncos", "Lions", "Packers", "Texans",
                 "Colts", "Jaguars", "Chiefs", "Raiders", "Chargers", "Rams", "Dolphins", "Vikings", "Patriots", "Saints", "Giants", "Jets", "Eagles",
                 "Steelers", "49ers", "Seahawks", "Buccaneers", "Titans", "Commanders")  # Sleeper names a defense "Baltimore Ravens"


def _minor(name: str) -> bool:
    return any(m in name for m in MINOR) or name.rsplit(" ", 1)[-1] in NFL_NICKNAMES


def move_analysis(provider: Provider, txs: list, teams: dict, source: str = "fantasycalc", dynasty: bool | None = None, limit: int = 14) -> dict | None:
    """Each recent move with what it means for the team that made it: the players' positions and ages, whether it fills a need, and
    the team's window, needs and strengths (no values). Football only. This is what lets a post analyse a move instead of listing it."""
    info, _, assets = dynasty_assets(provider, dynasty=dynasty, source=source)
    if info.sport != "nfl":
        return None
    dynasty = info.dynasty if dynasty is None else dynasty
    context = {r["team"].strip(): r for r in public_outlook(outlook(assets, info.starter_slots))}
    idx = {player_key(e["name"]): e for e in projections(info.ppr, provider.cache)}

    def who(name: str) -> dict:
        e = idx.get(player_key(name)) or {}
        out = {"name": name}
        if e.get("pos"):
            out["position"] = e["pos"]
        if dynasty and e.get("age"):  # ages and rookie status are long-term ideas: only meaningful in a dynasty league
            out["age"] = round(e["age"])
        if dynasty and e.get("rookie"):
            out["rookie"] = True
        return out

    def side(tid: str, got: list[dict], gave: list[dict], picks_in: list[str], picks_out: list[str]) -> dict:
        t = teams[tid]
        c = context.get(t.name.strip(), {})
        out = {"team": t.name.strip(), "needs": c.get("needs", []), "strengths": c.get("strengths", []), "win_now_rank": c.get("win_now_rank")}
        if dynasty:  # windows, future rank and roster age are long-term ideas: they only mean something in a dynasty league
            out.update({"window": (c.get("window") or "").split(" ", 1)[-1], "future_rank": c.get("future_rank"), "roster_age": c.get("avg_age")})
        if got:
            out["gets"] = got
        if gave:
            out["gives_up"] = gave
        if picks_in:
            out["picks_received"] = picks_in
        if picks_out:
            out["picks_sent"] = picks_out
        need = set(c.get("needs", []))
        out["fills_a_need"] = sorted({p["position"] for p in got if p.get("position") in need})
        ages = lambda xs: [p["age"] for p in xs if p.get("age")]  # noqa: E731
        if dynasty and ages(got) and ages(gave):
            a, b = sum(ages(got)) / len(ages(got)), sum(ages(gave)) / len(ages(gave))
            out["age_move"] = "younger" if a < b - 1 else "older" if a > b + 1 else "about the same age"
        return out

    moves, skipped = [], 0
    for tx in txs:
        sides = []
        for tid in tx.team_ids:
            if tid not in teams:
                continue
            got = [who(n) for n, t in tx.adds if t == tid and not _minor(n)]
            gave = [who(n) for n, t in tx.drops if t == tid and not _minor(n)]
            picks_in = [p for p, t in tx.picks if t == tid]
            picks_out = [p for p, t in tx.picks if t != tid] if tx.kind == "trade" else []
            if got or gave or picks_in or picks_out:
                sides.append(side(tid, got, gave, picks_in, picks_out))
        if not sides:
            skipped += 1
            continue
        move = {"type": {"waiver": "waiver claim", "free_agent": "free-agent pickup", "trade": "trade"}.get(tx.kind, tx.kind), "sides": sides}
        if tx.bid:
            move["faab_spent"] = tx.bid
        moves.append(move)
    if not moves:
        return None
    return {"note": "Each move with the team's needs and strengths (and, in dynasty leagues, its window) (no player values) and the players' positions and ages. "
                    "Use it to say what a move means: does it fill a need, does it fit the team's window (dynasty only), did it get younger or older, was the "
                    "FAAB bid big. A pickup that doesn't touch a team's needs or window is depth, not news. This is " + ("a dynasty" if dynasty else "a redraft") +
                    " league" + ("." if dynasty else ": don't talk about windows, rebuilding or long-term plans."),
            "moves": moves[:limit], "defense_and_kicker_moves_skipped": skipped}
