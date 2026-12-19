"""Live draft-day posts, run on your own computer during the draft.

    fantasybot draft-live --league "7G Dynasty League"
    fantasybot draft-live --league "7G Dynasty League" --dry-run   # print each round instead of posting
    fantasybot draft-live --league "7G Dynasty League" --ai        # the AI writes each round post

Polls the league's draft, and after each completed round posts its picks with a value grade to that league's own webhook.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace

from .analysis.draft_strategy import DraftSetup, Prospect, build_pool, pick_order
from .analysis.names import player_key
from .config import Config, LeagueConfig, load_config
from .delivery.discord import DiscordError, post_to_discord
from .history import HistoryStore, now, slug
from .net import budget, redact, write_json_atomic
from .services import friendly_error, make_provider, usable_writers, write_message
from .values import load_values, ordinal

POLL_SECONDS = 30
GRADE_BANDS = ((1.0, "A+"), (0.5, "A"), (0.15, "B"), (-0.15, "C"), (-0.5, "D"))
STEAL, REACH = 0.15, -0.15


@dataclass
class LivePick:
    overall: int
    round: int
    team_id: str
    player_id: str
    name: str
    position: str = ""


@dataclass
class LiveDraft:
    kind: str
    teams: int
    rounds: int
    reversal_round: int = 0
    order: list[str] = field(default_factory=list)  # team ids by draft slot; empty until the platform or round 1 shows it
    picks: list[LivePick] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return len(self.picks) >= self.teams * self.rounds

    @property
    def rounds_done(self) -> int:
        return min(len(self.picks) // self.teams, self.rounds)


@dataclass
class GradedPick:
    pick: LivePick
    team: str
    rank: int | None  # where the value ranking puts the player, 1 = best
    grade: str
    verdict: str

    @property
    def gap(self) -> int | None:
        """Picks later than the value rank (positive: a steal) or earlier (negative: a reach)."""
        return None if self.rank is None else self.pick.overall - self.rank


def read_draft(provider) -> LiveDraft | None:
    """The league's draft as it stands now, or None before it has started."""
    teams = len(provider.teams())
    board = provider.upcoming_draft()
    if board is not None:
        order = [t for t, _ in sorted(board.slot_by_team.items(), key=lambda kv: kv[1])]
        picks = [LivePick(n, (n - 1) // board.teams + 1, str(t), str(pid), *board.players.get(str(pid), (str(pid), ""))) for n, t, pid in sorted(board.picks)]
        return LiveDraft(board.kind, board.teams, board.rounds, board.reversal_round, order, picks)
    done = provider.draft()
    if done is None or not done.picks:
        return None
    rounds = done.rounds or max(max(p.round for p in done.picks), provider.info().roster_size)
    picks = [LivePick(p.overall, p.round, str(p.team_id), "", p.player, p.position) for p in sorted(done.picks, key=lambda p: p.overall)]
    return LiveDraft(done.kind, teams, rounds, 0, [p.team_id for p in picks[:teams]] if len(picks) >= teams else [], picks)


def grade_picks(picks: list[LivePick], pool: list[Prospect], teams: int, names: dict[str, str]) -> list[GradedPick]:
    """Each pick against where the value ranking puts that player; a player the ranking doesn't hold is left ungraded."""
    by_id = {p.id: i for i, p in enumerate(pool, 1)}
    by_name = {player_key(p.name): i for i, p in enumerate(pool, 1)}
    out = []
    for pick in picks:
        rank = by_id.get(pick.player_id) or by_name.get(player_key(pick.name))
        team = names.get(pick.team_id, f"Team {pick.team_id}")
        if rank is None:
            out.append(GradedPick(pick, team, None, "-", "not ranked"))
            continue
        ratio = (pick.overall - rank) / teams
        grade = next((g for floor, g in GRADE_BANDS if ratio >= floor), "F")
        verdict = "steal" if ratio >= STEAL else "reach" if ratio <= REACH else "fair value"
        out.append(GradedPick(pick, team, rank, grade, verdict))
    return out


def clock_team(draft: LiveDraft, overall: int, names: dict[str, str]) -> str | None:
    """The team picking at overall pick `overall`, or None when the draft order isn't known yet."""
    if len(draft.order) != draft.teams or overall > draft.teams * draft.rounds:
        return None
    setup = DraftSetup(draft.teams, draft.rounds, 1, kind="snake" if draft.kind != "linear" else "linear", reversal_round=draft.reversal_round)
    team = draft.order[pick_order(setup)[overall - 1] - 1]
    return names.get(team, f"Team {team}")


def round_facts(lg: LeagueConfig, season: int, dynasty: bool, draft: LiveDraft, rnd: int, graded: list[GradedPick], names: dict[str, str]) -> dict:
    mine = [g for g in graded if g.pick.round == rnd]
    ranked = [g for g in mine if g.gap is not None]
    best = max(ranked, key=lambda g: g.gap, default=None)
    worst = min(ranked, key=lambda g: g.gap, default=None)
    row = lambda g: {  # noqa: E731
        "pick": g.pick.overall, "team": g.team, "player": g.pick.name, "position": g.pick.position, "grade": g.grade,
        "verdict": g.verdict, "value_rank": g.rank, "picks_later_than_value_rank": g.gap,
    }
    facts: dict = {
        "report": "draft_live",
        "league": {"name": lg.name, "sport": lg.sport, "season": season, "dynasty": dynasty},
        "round": rnd, "rounds": draft.rounds, "teams": draft.teams,
        "picks": [row(g) for g in mine],
        "steal": row(best) if best and best.verdict == "steal" else None,
        "reach": row(worst) if worst and worst.verdict == "reach" else None,
        "draft_complete": rnd >= draft.rounds,
        "grading": "Grades compare each pick's overall number with the player's rank by trade value; positive picks_later_than_value_rank is a steal, negative a reach.",
    }
    if rnd < draft.rounds:
        facts["on_the_clock"] = {"pick": rnd * draft.teams + 1, "team": clock_team(draft, rnd * draft.teams + 1, names)}
    return facts


def template_post(facts: dict) -> str:
    def line(r: dict) -> str:
        pos = f" ({r['position']})" if r["position"] else ""
        why = f"value rank {r['value_rank']}, taken {ordinal(r['pick'])}" if r["value_rank"] else "no value rank"
        return f"{r['pick']}. {r['team']}: {r['player']}{pos}, {r['grade']} {r['verdict']} ({why})"

    rows = facts["picks"]
    lines = [f"**Round {facts['round']} is in** (picks {rows[0]['pick']} to {rows[-1]['pick']})"] + [line(r) for r in rows]
    for label, key in (("Steal of the round", "steal"), ("Biggest reach", "reach")):
        if facts[key]:
            r = facts[key]
            lines.append(f"{label}: {r['player']} to {r['team']}, taken {ordinal(r['pick'])} with a value rank of {r['value_rank']}.")
    if facts["draft_complete"]:
        lines.append("That's the draft: every pick is in.")
    elif (clock := facts.get("on_the_clock")) and clock["team"]:
        lines.append(f"Round {facts['round'] + 1} opens with {clock['team']} on the clock (pick {clock['pick']}).")
    return "\n".join(lines)


class Progress:
    """The last round posted for one league, kept in its history folder so a restart never reposts a round."""

    def __init__(self, path: Path | None):
        self.path = path
        self.data = {"posted_round": 0, "pending": None}
        if path and path.is_file():
            try:
                self.data.update(json.loads(path.read_text()))
            except ValueError:
                raise RuntimeError(f"{path} is unreadable; fix or delete it (and check which rounds were posted) before restarting") from None

    @property
    def posted_round(self) -> int:
        return self.data["posted_round"]

    def save(self) -> None:
        if self.path:
            write_json_atomic(self.path, {**self.data, "updated_at": now()}, indent=1)


def post_rounds(cfg: Config, lg: LeagueConfig, draft: LiveDraft, graded: list[GradedPick], names: dict[str, str], prog: Progress, *,
                season: int, dynasty: bool, writers: list[str], dry_run: bool, post=post_to_discord, out=print) -> None:
    """Post every completed round not yet posted, oldest first; a round half-sent before a crash finishes first."""
    def send(pending: dict) -> None:
        if dry_run:
            out(f"----- [{lg.name}] round {pending['round']} (dry run) -----\n{pending['text']}")
        else:
            def sent(n: int) -> None:
                pending["sent"] = n
                prog.save()

            post(lg.webhook_url(), pending["text"], cfg.discord_username, cfg.discord_avatar_url, start=pending["sent"], on_sent=sent)
        prog.data.update(posted_round=pending["round"], pending=None)
        prog.save()
        out(f"[{lg.name}] round {pending['round']} posted" if not dry_run else f"[{lg.name}] round {pending['round']} printed")

    if prog.data["pending"]:
        send(prog.data["pending"])
    for rnd in range(prog.posted_round + 1, draft.rounds_done + 1):
        facts = round_facts(lg, season, dynasty, draft, rnd, graded, names)
        text = write_ai(cfg, lg, facts, writers) if writers else template_post(facts)
        prog.data["pending"] = {"round": rnd, "text": text, "sent": 0}
        prog.save()
        send(prog.data["pending"])


def write_ai(cfg: Config, lg: LeagueConfig, facts: dict, writers: list[str]) -> str:
    """The AI's round post; the plain template if every writer fails, since a missed round can't be written later."""
    try:
        return write_message(cfg, lg, "draft_live", facts, writers)[0]
    except Exception as e:
        print(redact(f"[{lg.name}] AI writer failed ({e}); posting the plain template"), file=sys.stderr)
        return template_post(facts)


@dataclass
class Session:
    """One league's draft: the value ranking is loaded once, then each poll reads the draft fresh."""

    cfg: Config
    lg: LeagueConfig
    store: HistoryStore
    dry_run: bool
    ai: bool
    pool: list[Prospect] | None = None
    dynasty: bool = False
    progress: Progress | None = None

    def poll(self, provider, post=post_to_discord, out=print) -> bool:
        """Post any newly completed rounds; True once the draft is over and every round is posted."""
        draft = read_draft(provider)
        if draft is None:
            out(f"[{self.lg.name}] the draft hasn't started")
            return False
        if draft.kind == "auction":
            raise SystemExit("draft-live handles snake and linear drafts; this is an auction")
        info = provider.info()
        if self.pool is None:
            self.dynasty = self.lg.is_dynasty(provider)
            setup = DraftSetup(draft.teams, draft.rounds, 1, superflex=info.superflex, ppr=info.ppr, dynasty=self.dynasty)
            book = load_values(replace(info, superflex=setup.superflex, ppr=setup.ppr), draft.teams, provider.cache, dynasty=self.dynasty, source=self.lg.values)
            rookie_year = max((v.rookie_year or 0 for v in book.players.values()), default=0) or None if self.dynasty and draft.rounds <= 6 else None
            self.pool = build_pool(book, rookie_year)
        if self.progress is None:
            if not self.dry_run:
                self.store.bind(self.lg)
            self.progress = Progress(None if self.dry_run else self.store.root / slug(self.lg.name) / f"draft-live-{info.season}.json")
        names = {t.id: t.name for t in provider.teams()}
        graded = grade_picks(draft.picks, self.pool, draft.teams, names)
        writers = usable_writers(self.cfg, SimpleNamespace(no_llm=False)) if self.ai else []
        post_rounds(self.cfg, self.lg, draft, graded, names, self.progress, season=info.season, dynasty=self.dynasty, writers=writers,
                    dry_run=self.dry_run, post=post, out=out)
        return draft.complete and self.progress.posted_round >= draft.rounds


def run(session: Session, make=None, sleep=time.sleep, interval: float = POLL_SECONDS, once: bool = False, post=post_to_discord, out=print) -> None:
    """Poll until the draft is complete and every round is posted; a failed poll is reported and tried again."""
    make = make or make_provider
    while True:
        budget.new_run()
        try:
            if session.poll(make(session.lg), post, out):
                out(f"[{session.lg.name}] the draft is complete and every round is posted")
                return
        except (SystemExit, KeyboardInterrupt):
            raise
        except Exception as e:
            out(f"[{session.lg.name}] poll failed: {friendly_error(e)}; trying again in {int(interval)}s")
        if once:
            return
        sleep(interval)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="fantasybot draft-live", description="Post a graded round recap to the league's Discord after each round of its draft")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--league", required=True, help="league name from config")
    p.add_argument("--dry-run", action="store_true", help="print each round post instead of posting it, and save no progress")
    p.add_argument("--ai", action="store_true", help="have the AI write each round post (a plain template otherwise: instant and free)")
    p.add_argument("--interval", type=float, default=POLL_SECONDS, help="seconds between checks of the draft")
    p.add_argument("--once", action="store_true", help="check the draft one time and stop")
    p.add_argument("--history-dir", help="where progress is saved (default: history, or history.dir in config)")
    args = p.parse_args(argv)

    cfg = load_config(args.config)
    budget.configure(cfg.limits)
    try:
        lg = cfg.league(args.league)
    except LookupError as e:
        sys.exit(str(e))
    if not args.dry_run:
        from .__main__ import check_webhook

        try:
            check_webhook(lg, SimpleNamespace(dry_run=False, out_dir=None, write_only=False, review_only=False, test=False), None)
        except DiscordError as e:
            sys.exit(f"error: {e}")
    session = Session(cfg, lg, HistoryStore(args.history_dir or cfg.history_dir), args.dry_run, args.ai)
    print(f"[{lg.name}] watching the draft every {int(args.interval)}s; Ctrl-C to stop" + (" (dry run)" if args.dry_run else ""))
    try:
        run(session, interval=args.interval, once=args.once)
    except KeyboardInterrupt:
        print("\nstopped; run the same command to pick up where it left off")


if __name__ == "__main__":
    main()
