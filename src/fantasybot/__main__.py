"""CLI entry point.

    python -m fantasybot --league all --report recap
    python -m fantasybot --league my-league --report preview --week 7 --dry-run
    python -m fantasybot --league my-league --backfill --out-dir backfill   # draft + every past week

Every report is saved to the history folder (see history.py): already-posted reports
are skipped, unchanged reports reuse their saved text (no AI call), and the AI gets
week-over-week trends and recent posts for continuity.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from .config import Config, LeagueConfig, load_config
from .delivery.discord import DiscordError, post_to_discord, validate_webhook
from .history import HistoryStore, facts_hash, label_for, now
from .net import budget
from .report import build_facts, past_weeks, resolve_week
from .writer.common import build_request, redact
from .writer.fallback import write_fallback
from .writer.registry import WRITERS
from .writer.tables import render_tables


def make_provider(lg: LeagueConfig):
    if lg.platform == "sleeper":
        from .providers.sleeper import SleeperProvider

        return SleeperProvider(lg.league_id)
    if lg.platform == "espn":
        from .providers.espn import EspnProvider

        return EspnProvider(
            lg.league_id,
            sport=lg.sport,
            season=lg.resolved_season(),
            espn_s2=lg.secret("ESPN_S2"),
            swid=lg.secret("ESPN_SWID"),
        )
    raise SystemExit(f"Unknown platform {lg.platform!r} (use 'espn' or 'sleeper')")


def usable_writers(cfg: Config, args) -> list[str]:
    """Configured AI writers that are set up on this machine, in preference order."""
    return [] if args.no_llm else [w for w in cfg.writers if WRITERS[w].available()]


def write_message(cfg: Config, lg: LeagueConfig, report: str, facts: dict, writers: list[str]) -> tuple[str, str]:
    """Try each AI writer in order, then the plain template. Returns (text with tables, writer used)."""
    if writers:
        system, user = build_request(cfg.prompt_for(lg, report), facts)
    for name in writers:
        try:
            text = WRITERS[name].write(system, user, cfg.model_for(name), cfg.temperature)
            return render_tables(text, facts), name
        except Exception as e:
            print(redact(f"[{lg.name}] {name} writer failed: {e}"), file=sys.stderr)
    return render_tables(write_fallback(facts), facts), "template"


def check_webhook(lg: LeagueConfig, args) -> None:
    """Fail before spending API calls if we'd have nowhere valid to post."""
    if args.dry_run or args.out_dir:
        return
    url = lg.webhook_url()
    if not url:
        raise DiscordError(f"no webhook: set DISCORD_WEBHOOK_{lg.env_key} or DISCORD_WEBHOOK_URL")
    validate_webhook(url)


def run_one(cfg: Config, lg: LeagueConfig, report: str, args, store: HistoryStore, provider=None, week: int | None = None) -> None:
    provider = provider or make_provider(lg)
    week = resolve_week(provider, report, week or args.week)
    season, label = provider.info().season, label_for(report, week)
    sending = not (args.dry_run or args.out_dir)
    record = store.load(lg.name, season, label)

    if sending and record and record.get("posted_at") and not args.repost:
        print(f"[{lg.name}] {label} already posted {record['posted_at']}; skipping (use --repost to send again)")
        return

    facts = build_facts(provider, report, week, lg.context, lg.reminders)
    if args.dump_facts:
        print(json.dumps(facts, indent=2))
    digest, writers = facts_hash(facts), usable_writers(cfg, args)

    reusable = record and record.get("message") and record.get("facts_hash") == digest and record.get("writer") == (writers or ["template"])[0]
    if reusable and not args.regenerate:
        message = record["message"]
        print(f"[{lg.name}] {label}: data unchanged, reusing saved text (no AI call)")
    else:
        context = store.context(lg.name, season, report, week, cfg.previous_posts)
        message, used = write_message(cfg, lg, report, {**facts, "history": context} if context else facts, writers)
        record = {
            "league": lg.name, "season": season, "report": report, "week": week, "label": label,
            "facts": facts, "facts_hash": digest, "message": message, "writer": used,
            "model": cfg.model_for(used) if used in WRITERS else None, "written_at": now(),
            "posted_at": (record or {}).get("posted_at"),
        }
        store.save(record)

    if args.out_dir:
        path = Path(args.out_dir) / lg.name / f"{label}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(message)
        print(f"[{lg.name}] wrote {path}")
    if args.dry_run:
        print(f"----- [{lg.name}] {label} (dry run, {len(message)} chars) -----")
        print(message)
    if not sending:
        return
    post_to_discord(lg.webhook_url(), message, cfg.discord_username, cfg.discord_avatar_url)
    record["posted_at"] = now()
    store.save(record)  # saved right away, so a later failure can't cause a double post
    print(f"[{lg.name}] posted {label}")


def run_league(cfg: Config, lg: LeagueConfig, args, store: HistoryStore) -> None:
    check_webhook(lg, args)
    provider = make_provider(lg)
    if not provider.info().in_season and not args.force and not args.backfill and args.report != "draft":
        print(f"[{lg.name}] league is not in season; skipping (use --force to override)")
        return
    if not args.backfill:
        run_one(cfg, lg, args.report, args, store, provider)
        return

    jobs: list[tuple[str, int | None]] = []
    if not args.skip_draft and args.from_week is None:
        jobs.append(("draft", None))
    weeks = past_weeks(provider.info(), provider.schedule())
    weeks = [w for w in weeks if (args.from_week or 1) <= w <= (args.to_week or w)]
    jobs += [(args.report or "recap", w) for w in weeks]
    print(f"[{lg.name}] backfilling: {', '.join(r if w is None else f'week {w}' for r, w in jobs)}")
    for report, week in jobs:  # pacing between AI calls/posts is handled by net.budget
        try:
            run_one(cfg, lg, report, args, store, provider, week)
        except LookupError as e:
            print(f"[{lg.name}] skipping {report}: {e}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="fantasybot", description="Weekly fantasy league updates for Discord")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--league", default="all", help="league name from config, or 'all'")
    p.add_argument("--report", help="report type: recap, preview, draft (matches prompts/<report>.md)")
    p.add_argument("--week", type=int, help="override the week (default: auto-detect)")
    p.add_argument("--dry-run", action="store_true", help="print instead of posting")
    p.add_argument("--no-llm", action="store_true", help="skip Gemini and use the plain template")
    p.add_argument("--force", action="store_true", help="run even if the league is out of season")
    p.add_argument("--dump-facts", action="store_true", help="print the facts JSON sent to the LLM")
    p.add_argument("--out-dir", help="save each message as a markdown file here instead of posting")
    b = p.add_argument_group("backfill (catch up on weeks that already happened)")
    b.add_argument("--backfill", action="store_true", help="draft report + a recap for every finished week")
    b.add_argument("--from-week", type=int, help="first week to backfill (skips the draft report)")
    b.add_argument("--to-week", type=int, help="last week to backfill")
    b.add_argument("--skip-draft", action="store_true", help="don't include the draft report")
    h = p.add_argument_group("history (saved reports)")
    h.add_argument("--history-dir", help="where reports are saved (default: history, or history.dir in config)")
    h.add_argument("--repost", action="store_true", help="post again even if this report was already posted")
    h.add_argument("--regenerate", action="store_true", help="write new text even if the data hasn't changed")
    args = p.parse_args(argv)
    if not args.report and not args.backfill:
        p.error("--report is required unless --backfill is used")
    if args.report and not re.fullmatch(r"[a-z0-9_-]{1,40}", args.report):
        p.error("--report must be a simple name like recap or preview (it maps to prompts/<report>.md)")

    cfg = load_config(args.config)
    budget.configure(cfg.limits)
    store = HistoryStore(args.history_dir or cfg.history_dir)
    leagues = cfg.leagues if args.league == "all" else [cfg.league(args.league)]
    failures = 0
    for lg in leagues:
        if args.league == "all" and not args.backfill and args.report not in lg.reports:
            continue
        try:
            run_league(cfg, lg, args, store)
        except SystemExit:
            raise
        except Exception as e:
            failures += 1
            print(redact(f"[{lg.name}] failed: {type(e).__name__}: {e}"), file=sys.stderr)
    print(budget.summary())
    if failures:
        sys.exit(1)


if __name__ == "__main__":
    main()
