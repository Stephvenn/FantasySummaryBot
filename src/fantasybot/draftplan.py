"""Draft strategy tool: your picks, who'll likely be there, and what to take.

    # A league in config.yaml: reads its lineup, team count and (on Sleeper) the draft order
    # and any picks already made, so it also works live during the draft.
    python -m fantasybot.draftplan --league "7G Dynasty League" --team dougaccino
    # Any draft, e.g. a mock or a new league:
    python -m fantasybot.draftplan --teams 12 --slot 5 --rounds 15 --ppr 0.5 \\
        --lineup "QB,RB,RB,WR,WR,TE,FLEX,K,DEF"
    # Mid-draft on ESPN (or anywhere): list who's gone and who you took
    python -m fantasybot.draftplan --league espn --slot 5 --taken "Gibbs, Chase, Bijan" --mine "Nacua"

Prints the plan, then AI advice (prompts/draft_plan.md) unless --no-llm. Nothing is posted.
The functions below are shared with the chat UI (chat/tools.py).
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace

from .services import friendly_error, make_provider, usable_writers, write_message
from .analysis.draft_strategy import DEFAULT_LINEUP, SIMS, DraftSetup, advance_to_my_pick, build_pool, draft_plan, find_prospect
from .analysis.names import match
from .config import Config, load_config
from .models import LeagueInfo
from .net import DiskCache, budget
from .trade import split_list
from .values import load_values


def plan_facts(
    cfg: Config,
    league: str | None = None,
    team: str | None = None,
    slot: int | None = None,
    teams: int | None = None,
    rounds: int | None = None,
    kind: str | None = None,
    third_round_reversal: bool | None = None,
    lineup: list[str] | None = None,
    superflex: bool | None = None,
    ppr: float | None = None,
    dynasty: bool | None = None,
    rookies_only: bool | None = None,
    taken: list[str] = (),
    mine: list[str] = (),
    mock: bool = False,
    values: str | None = None,
) -> dict:
    """Anything not given comes from the league (when one is named), else common defaults.
    With `mock`, the other managers make their picks until you're on the clock (a practice draft):
    pass every pick so far back in as `taken` (theirs) and `mine` (yours) to continue it."""
    lg = cfg.league(league) if league else None
    info, board, cache, slot_by_team, team_ids = None, None, DiskCache(), {}, {}
    if lg:
        provider = make_provider(lg)
        info, board, cache = provider.info(), provider.upcoming_draft(), provider.cache
        dynasty = lg.is_dynasty(provider) if dynasty is None else dynasty
        team_ids = {t.id: t for t in provider.teams()}
        slot_by_team = board.slot_by_team if board else {}
        team = team or lg.my_team
        if slot is None and team and slot_by_team:
            hits = match(team, team_ids.values(), lambda t: f"{t.name} {t.owner}", initials=False)
            slot = slot_by_team.get(hits[0].id) if len(hits) == 1 else None
    if slot is None:
        raise LookupError("which draft slot are you picking from? (the league's draft order isn't set yet)")

    n_teams = teams or (board.teams if board else None) or len(team_ids) or 12
    setup = DraftSetup(
        teams=n_teams,
        rounds=rounds or (board.rounds if board else None) or (info.roster_size if info else 0) or 15,
        slot=slot,
        lineup=tuple(lineup or (info.lineup if info else ()) or DEFAULT_LINEUP),
        kind=kind or (board.kind if board else "snake"),
        reversal_round=3 if third_round_reversal else (board.reversal_round if board and third_round_reversal is None else 0),
        dynasty=bool(dynasty),
        superflex=superflex if superflex is not None else bool(info and info.superflex) or (lineup or ()).count("QB") > 1 or "SUPER_FLEX" in (lineup or ()),
        ppr=ppr if ppr is not None else (info.ppr if info else 1.0),
    )
    fmt = info or LeagueInfo(name="Mock draft", platform="sleeper", sport="nfl", season=0, current_week=0, reg_season_weeks=0, playoff_teams=0)
    source = values or (lg.values if lg else "fantasycalc")
    book = load_values(replace(fmt, superflex=setup.superflex, ppr=setup.ppr, lineup=setup.lineup), n_teams, cache,
                       dynasty=setup.dynasty, source=source)

    # A short dynasty draft after the startup is a rookie draft: only the newest class.
    if rookies_only is None:
        rookies_only = bool(setup.dynasty and board and board.rounds <= 6)
    rookie_year = max((v.rookie_year or 0 for v in book.players.values()), default=0) if rookies_only else None
    pool = build_pool(book, rookie_year)

    taken_ids = [find_prospect(pool, q).id for q in taken]
    mine_ids = [find_prospect(pool, q).id for q in mine]
    rosters: dict[int, list] = {}
    if board and board.picks:
        by_id = {p.id: p for p in pool}
        for _, tid, pid in board.picks:
            taken_ids.append(pid)
            if pid in by_id and tid in slot_by_team:
                rosters.setdefault(slot_by_team[tid], []).append(by_id[pid])
    mock_picks = []
    if mock:
        made = advance_to_my_pick(pool, setup, set(taken_ids) | set(mine_ids), rosters)
        taken_ids += [p.id for _, _, p in made]
        mock_picks = [f"{o}. (slot {s}) {p.name} ({p.position})" for o, s, p in made]
    facts = draft_plan(pool, setup, taken=taken_ids, mine=mine_ids, rosters=rosters, sims=100 if mock else SIMS)
    if mock:
        by_id = {p.id: p.name for p in pool}
        facts["mock_draft"] = {
            "picks_since_your_last_turn": mock_picks,
            "taken_so_far": [by_id[i] for i in taken_ids if i in by_id],
            "draft_over": not facts["on_the_clock_now"],
            "how_to_continue": "Pick a player; call again with mock=true, taken=taken_so_far and mine=your picks so far.",
        }
    facts["league"] = lg.name if lg else None
    facts["draft_status"] = board.status if board else "not on the platform yet" if lg else "mock"
    if rookies_only:
        facts["setup"]["rookie_draft"] = f"{rookie_year} rookie class only"
    return facts


def _print(facts: dict) -> None:
    s = facts["setup"]
    print(f"{s['teams']} teams, {s['rounds']} rounds, {s['draft_type']}, slot {s['your_slot']} - {s['league_type']}, "
          f"{'superflex, ' if s['superflex'] else ''}{s['ppr']} PPR; lineup {' '.join(s['lineup'])}")
    print(f"Current pick {facts['current_pick']}. Best available: " + "; ".join(facts["best_available_now"][:5]))
    for p in facts["your_picks"]:
        print(f"\nRound {p['round']} (pick {p['overall']}): simulations took " + "; ".join(p["simulations_took"]))
        if p["likely_available"]:
            print("  likely there: " + "; ".join(p["likely_available"]))
    for pos, rows in facts["position_tiers"].items():
        print(f"\n{pos} tiers: " + " | ".join(f"T{r['tier']} {', '.join(r['players'][:4])} (gone ~{r['usually_gone_by_pick']})" for r in rows))
    if facts["late_round_positions"]:
        print("\n" + facts["late_round_positions"])


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="fantasybot.draftplan", description="Plan your draft or get live pick advice")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--league", help="league name from config (reads its settings); leave out for a mock draft")
    p.add_argument("--team", help="your team (default: my_team in config), to find your slot in the draft order")
    p.add_argument("--slot", type=int, help="your draft position (1 = first pick)")
    p.add_argument("--teams", type=int)
    p.add_argument("--rounds", type=int)
    p.add_argument("--linear", action="store_true", help="same order every round instead of a snake")
    p.add_argument("--third-round-reversal", action="store_true")
    p.add_argument("--lineup", help='starting slots, e.g. "QB,RB,RB,WR,WR,TE,FLEX,SUPER_FLEX"')
    p.add_argument("--superflex", action="store_true")
    p.add_argument("--ppr", type=float, help="points per reception: 0, 0.5 or 1")
    p.add_argument("--dynasty", action="store_true", help="dynasty startup (long-term values)")
    p.add_argument("--rookies", action="store_true", help="rookie draft: only the newest rookie class")
    p.add_argument("--taken", help="players already drafted by other teams, comma-separated")
    p.add_argument("--mine", help="players you've already drafted, comma-separated")
    p.add_argument("--values", choices=("fantasycalc", "model"), help="value source (default: the league's `values` setting)")
    p.add_argument("--no-llm", action="store_true")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)

    cfg = load_config(args.config)
    budget.configure(cfg.limits)
    try:
        facts = plan_facts(
            cfg, args.league, args.team, args.slot, args.teams, args.rounds, "linear" if args.linear else None,
            args.third_round_reversal or None, split_list(args.lineup) or None, args.superflex or None, args.ppr,
            args.dynasty or None, args.rookies or None, split_list(args.taken), split_list(args.mine), values=args.values,
        )
    except LookupError as e:
        sys.exit(f"error: {e}")
    except Exception as e:
        sys.exit(f"error: {friendly_error(e)}")
    _print(facts)
    if args.json:
        print(json.dumps(facts, indent=2))
    writers = usable_writers(cfg, args)
    if writers:
        lg = cfg.league(args.league) if args.league else cfg.leagues[0]
        print("\n" + write_message(cfg, lg, "draft_plan", facts, writers)[0])
    print("\n" + budget.summary(), file=sys.stderr)


if __name__ == "__main__":
    main()
