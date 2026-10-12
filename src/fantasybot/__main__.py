"""CLI entry point.

    python -m fantasybot --league all --report recap
    python -m fantasybot --league my-league --report preview --week 7 --dry-run
    python -m fantasybot --league my-league --backfill --out-dir backfill   # draft + every past week
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

from .config import Config, LeagueConfig, load_config
from .delivery.discord import DiscordError, post_to_discord, validate_webhook
from .report import build_facts, past_weeks
from .writer.fallback import write_fallback


SECRET_ENV_PREFIXES = ("DISCORD_WEBHOOK", "ESPN_S2", "ESPN_SWID", "GEMINI_API_KEY")


def redact(text: str) -> str:
    """Defense in depth: scrub any configured secret from text before it's printed to logs."""
    for key, value in os.environ.items():
        if key.startswith(SECRET_ENV_PREFIXES) and len(value) >= 8:
            text = text.replace(value, "***")
    return text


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
            espn_s2=os.environ.get(f"ESPN_S2_{lg.env_key}") or os.environ.get("ESPN_S2"),
            swid=os.environ.get(f"ESPN_SWID_{lg.env_key}") or os.environ.get("ESPN_SWID"),
        )
    raise SystemExit(f"Unknown platform {lg.platform!r} (use 'espn' or 'sleeper')")


def write_message(cfg: Config, lg: LeagueConfig, report: str, facts: dict, use_llm: bool) -> str:
    api_key = os.environ.get("GEMINI_API_KEY")
    if use_llm and api_key:
        from .writer.gemini import write_with_gemini

        try:
            return write_with_gemini(cfg.prompt_for(lg, report), facts, api_key, cfg.model, cfg.temperature)
        except Exception as e:
            print(redact(f"[{lg.name}] LLM failed, using fallback template: {e}"), file=sys.stderr)
    elif use_llm:
        print(f"[{lg.name}] GEMINI_API_KEY not set, using fallback template", file=sys.stderr)
    return write_fallback(facts)


def check_webhook(lg: LeagueConfig, args) -> None:
    """Fail before spending API calls if we'd have nowhere valid to post."""
    if args.dry_run or args.out_dir:
        return
    url = lg.webhook_url()
    if not url:
        raise DiscordError(f"no webhook: set DISCORD_WEBHOOK_{lg.env_key} or DISCORD_WEBHOOK_URL")
    validate_webhook(url)


def run_one(cfg: Config, lg: LeagueConfig, report: str, args, provider=None, week: int | None = None) -> None:
    provider = provider or make_provider(lg)
    facts = build_facts(provider, report, week or args.week, lg.context, lg.reminders)
    if args.dump_facts:
        print(json.dumps(facts, indent=2))
    message = write_message(cfg, lg, report, facts, use_llm=not args.no_llm)
    label = "draft" if report == "draft" else f"week{facts['league']['week']:02d}-{report}"

    if args.out_dir:
        path = Path(args.out_dir) / lg.name / f"{label}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(message)
        print(f"[{lg.name}] wrote {path}")
    if args.dry_run or args.out_dir:
        if args.dry_run:
            print(f"----- [{lg.name}] {label} (dry run, {len(message)} chars) -----")
            print(message)
        return
    post_to_discord(lg.webhook_url(), message, cfg.discord_username, cfg.discord_avatar_url)
    print(f"[{lg.name}] posted {label}")


def run_league(cfg: Config, lg: LeagueConfig, args) -> None:
    check_webhook(lg, args)
    provider = make_provider(lg)
    if not provider.info().in_season and not args.force and not args.backfill and args.report != "draft":
        print(f"[{lg.name}] league is not in season; skipping (use --force to override)")
        return
    if not args.backfill:
        run_one(cfg, lg, args.report, args, provider)
        return

    jobs: list[tuple[str, int | None]] = []
    if not args.skip_draft and args.from_week is None:
        jobs.append(("draft", None))
    weeks = past_weeks(provider.info(), provider.schedule())
    weeks = [w for w in weeks if (args.from_week or 1) <= w <= (args.to_week or w)]
    jobs += [(args.report or "recap", w) for w in weeks]
    print(f"[{lg.name}] backfilling: {', '.join(r if w is None else f'week {w}' for r, w in jobs)}")
    for i, (report, week) in enumerate(jobs):
        if i and not (args.no_llm and (args.dry_run or args.out_dir)):
            time.sleep(args.delay)  # stay under Gemini free-tier rate limits and keep Discord tidy
        try:
            run_one(cfg, lg, report, args, provider, week)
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
    b.add_argument("--delay", type=float, default=8.0, help="seconds between backfill reports (default 8)")
    args = p.parse_args(argv)
    if not args.report and not args.backfill:
        p.error("--report is required unless --backfill is used")
    if args.report and not re.fullmatch(r"[a-z0-9_-]{1,40}", args.report):
        p.error("--report must be a simple name like recap or preview (it maps to prompts/<report>.md)")

    cfg = load_config(args.config)
    leagues = cfg.leagues if args.league == "all" else [cfg.league(args.league)]
    failures = 0
    for lg in leagues:
        if args.league == "all" and not args.backfill and args.report not in lg.reports:
            continue
        try:
            run_league(cfg, lg, args)
        except SystemExit:
            raise
        except Exception as e:
            failures += 1
            print(redact(f"[{lg.name}] failed: {type(e).__name__}: {e}"), file=sys.stderr)
    if failures:
        sys.exit(1)


if __name__ == "__main__":
    main()
