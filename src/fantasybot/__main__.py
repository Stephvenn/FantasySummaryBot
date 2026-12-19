"""CLI entry point."""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import board, callouts, pickem, season_memory, trade_court
from .analysis import gameday, reactions
from .analysis.rebrands import rebrands
from .config import PRIVATE_REPORTS, Config, LeagueConfig, load_config
from .gameday_report import nfl_games, skip_reason, upcoming_day
from .delivery.discord import (DiscordError, bot_id, channel_messages, messages_for, poll_votes, post_poll, post_to_discord,
                                reaction_count, validate_webhook)
from .history import HistoryStore, facts_hash, label_for, now, slug, sort_key
from .net import budget, write_json_atomic
from .report import build_facts
from .season import past_weeks, resolve_week
from .services import friendly_error, make_provider, usable_writers, write_message
from .writer.registry import WRITERS
from .wrapped import season_over


def sends_to_league(args) -> bool:
    return not (args.dry_run or args.out_dir or args.write_only or args.review_only)


def check_webhook(lg: LeagueConfig, args, report: str | None) -> None:
    """Fail before spending API calls if we'd have nowhere valid to post."""
    if not sends_to_league(args):
        return
    url = lg.webhook_url(report)
    if not url and report in PRIVATE_REPORTS:
        raise DiscordError(f"no personal webhook: set DISCORD_WEBHOOK_PERSONAL (or DISCORD_WEBHOOK_PERSONAL_{lg.env_key})")
    if not url and args.test:
        raise DiscordError("no test webhook: add DISCORD_WEBHOOK_TEST=... (or DISCORD_WEBHOOK_PERSONAL=...) to your .env, a webhook in your own server")
    if not url:
        raise DiscordError(f"no webhook for {lg.name}: set DISCORD_WEBHOOK_{lg.env_key}" + (" or DISCORD_WEBHOOK_URL" if lg.shared_webhook_ok else
                           " (each league needs its own webhook; the shared DISCORD_WEBHOOK_URL is only used when there is a single league)"))
    validate_webhook(url)


def run_one(cfg: Config, lg: LeagueConfig, report: str, args, store: HistoryStore, provider, week: int | None = None) -> None:
    store.bind(lg, getattr(provider, "earlier_league_ids", list))
    week = resolve_week(provider, report, week or args.week)
    day = None
    if report == "gameday":
        kicks = gameday.kickoffs(nfl_games(provider), provider.info().season, week)
        day = args.day or upcoming_day(kicks)
        if (why := skip_reason(provider.info(), week, day, kicks)):
            print(f"[{lg.name}] no game-day post: {why}")
            return
    season, label = provider.info().season, label_for(report, week, day)
    if report == "recap" and not args.force and any(not m.final for m in provider.schedule() if m.week == week):
        print(f"[{lg.name}] week {week} is still being played; skipping the recap (use --force to write it anyway)")
        return
    sending = sends_to_league(args)
    record = store.load(lg.name, season, label)

    if (sending or args.write_only) and record and record.get("posted_at") and not args.repost and not args.test:
        print(f"[{lg.name}] {label} already posted {record['posted_at']}; skipping (use --repost to send again)")
        return
    if args.if_missing and record and record.get("message") and not record.get("dry_run"):
        print(f"[{lg.name}] {label} is already written ({record.get('written_at')}); skipping")
        return

    if args.review_only:
        if not record or not record.get("message"):
            send_review_note(lg, f"No post is saved for {label} yet. The write job may be late or may have failed; check the Actions tab.")
        elif record.get("posted_at"):
            print(f"[{lg.name}] {label} was already posted; no review copy")
        else:
            send_review_copy(cfg, lg, report, label, record["message"])
        return

    if args.post_only:
        if not record or not record.get("message") or record.get("dry_run"):
            raise LookupError(f"no written post is saved for {label}: the overnight write job may have failed (run it again, or write it now with --write-only)"
                              + (" (only a dry run's draft is saved)" if record and record.get("dry_run") else ""))
        send_saved(cfg, lg, report, label, record, args, store, provider)
        return

    facts = build_facts(provider, report, week, lg.context, lg.reminders, dynasty=lg.is_dynasty(provider), league=lg, day=day)
    if report == "preview" and (record or {}).get("pickem"):
        pickem.lock_lines(facts, record["pickem"])
    if report in ("recap", "preview") and (renamed := renamed_since_last_post(facts, store, lg.name, season, report, week)):
        facts["rebrands"] = renamed
    if report in ("wrapped", "preview", "recap"):
        season_memory.add_to_facts(facts, provider, store, lg.name)
    if lg.pickem and report in ("recap", "gameday"):
        add_pickem(facts, lg, store, provider, season, week, report)
    read_callouts_at = add_callouts(facts, lg, store, season, week) if lg.pickem and report == "recap" else None
    if lg.pickem and report in ("recap", "wrapped"):
        add_trade_court(facts, lg, store, provider, season, week, report)
    if args.dump_facts:
        print(json.dumps(facts, indent=2))
    digest, writers = facts_hash(facts), usable_writers(cfg, args)

    reusable = record and record.get("message") and record.get("facts_hash") == digest and record.get("writer") == (writers or ["template"])[0]
    # Part of the saved text is already in the channel: finish it as written rather than send its start again with new words.
    half_sent = bool(record and record.get("message") and record.get("sent_chunks") and not record.get("posted_at") and not args.test)
    reused = bool(half_sent or (reusable and not args.regenerate))
    if reused:
        message = record["message"]
        print(f"[{lg.name}] {label}: " + ("finishing a post that was cut off partway, with the text it started with" if half_sent and (args.regenerate or not reusable)
                                          else "data unchanged, reusing saved text (no AI call)"))
        if record.pop("dry_run", None) and not args.dry_run:
            store.save(record)
    else:
        liked = read_reactions(lg, store, season, week) if report == "recap" else None
        context = store.context(lg.name, season, report, week, cfg.previous_posts, facts, day, liked)
        message, used, notebook = write_message(cfg, lg, report, {**facts, "history": context} if context else facts, writers)
        record = {
            "league": lg.name, "league_id": str(lg.league_id), "platform": lg.platform, "season": season, "report": report, "week": week, "day": day.isoformat() if day else None, "label": label,
            "facts": facts, "facts_hash": digest, "message": message, "writer": used,
            "model": cfg.model_for(used) if used in WRITERS else None, "written_at": now(),
            "posted_at": (record or {}).get("posted_at"),
            "variety": (context or {}).get("variety"),
            "notebook": notebook or ((context or {}).get("notebook") or {}).get("text"),
            "pickem": (record or {}).get("pickem"),
            "trade_court": (record or {}).get("trade_court"),
            "callouts_read_at": read_callouts_at,
            # Kept so reactions on the messages already posted can still be read.
            "message_ids": (record or {}).get("message_ids") if (record or {}).get("posted_at") else None,
            "channel_id": (record or {}).get("channel_id") if (record or {}).get("posted_at") else None,
        }
        record = {k: v for k, v in record.items() if v is not None or k in ("posted_at", "day", "model", "variety", "notebook", "pickem", "trade_court", "callouts_read_at")}
        if args.dry_run:
            record["dry_run"] = True  # a draft to reuse if the data holds, never a written post the timed jobs can count on
        store.save(record)
        publish_board(store, lg, season)

    if args.out_dir:
        path = Path(args.out_dir) / slug(lg.name) / f"{label}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(message)
        print(f"[{lg.name}] wrote {path}")
    if args.dry_run:
        print(f"----- [{lg.name}] {label} (dry run, {len(message)} chars) -----")
        print(message)
    if args.write_only:
        print(f"[{lg.name}] {label}: written and saved ({len(message)} chars, {record.get('writer')}); it will be posted by the post job")
        return
    if not sending:
        return
    send_saved(cfg, lg, report, label, record, args, store, provider)


def _send_private(lg: LeagueConfig, what: str, text: str, username: str | None = None, avatar_url: str | None = None) -> bool:
    """Post to your private server (DISCORD_WEBHOOK_PERSONAL), if you have one; a failure is printed, not raised."""
    try:
        url = lg.secret("DISCORD_WEBHOOK_PERSONAL")
        if url:
            post_to_discord(url, text, username, avatar_url)
        return bool(url)
    except Exception as e:
        print(f"[{lg.name}] could not send the {what}: {e}")
        return False


def send_review_copy(cfg: Config, lg: LeagueConfig, report: str, label: str, message: str) -> None:
    """Send a saved post to your private server before it goes to the league, so you can review it."""
    text = f"📝 **Review copy** · {lg.name} · {label} · posts to the league at its usual time\n{message}"
    if report not in PRIVATE_REPORTS and _send_private(lg, "review copy", text, cfg.discord_username, cfg.discord_avatar_url):
        print(f"[{lg.name}] sent a review copy to your private server")


def send_review_note(lg: LeagueConfig, text: str) -> None:
    print(f"[{lg.name}] {text}")
    _send_private(lg, "note", f"⚠️ **{lg.name}**: {text}")


def send_saved(cfg: Config, lg: LeagueConfig, report: str, label: str, record: dict, args, store: HistoryStore, provider=None) -> None:
    """Post a saved report's text and remember that it went out, then a preview's pick'em polls."""
    message = record["message"]
    if args.test and report not in PRIVATE_REPORTS:
        message = f"🧪 **Test post** · {lg.name} · {label}\n{message}"
    start = 0 if args.test or record.get("posted_at") else record.get("sent_chunks", 0)
    if start:
        print(f"[{lg.name}] {label}: resuming after the {start} message(s) that already went out")

    ids = (record.get("message_ids") or [])[:start]
    ids += [None] * (start - len(ids))

    def sent(n: int, posted: dict) -> None:
        del ids[n - 1:]
        ids.append(posted.get("id"))
        if not args.test:
            record["sent_chunks"] = n
            record["message_ids"] = list(ids)
            record["channel_id"] = posted.get("channel_id") or record.get("channel_id")
            store.save(record)

    post_to_discord(lg.webhook_url(report), message, cfg.discord_username, cfg.discord_avatar_url, start=start, on_sent=sent)
    if not args.test:
        record.pop("sent_chunks", None)
        record["posted_at"] = now()
        store.save(record)
    print(f"[{lg.name}] posted {label}" + (" (to your test server)" if args.test else ""))
    if report == "preview" and lg.pickem and provider is not None and not record.get("pickem"):
        try:
            post_pickem(cfg, lg, record, args, store, provider)
        except DiscordError as e:
            send_review_note(lg, f"the pick'em polls for {label} didn't all post: {e}")
    if report == "recap" and lg.pickem and provider is not None:
        try:
            post_next_polls(cfg, lg, record, args, store, provider)
        except DiscordError as e:
            send_review_note(lg, f"next week's pick'em polls didn't all post: {e}")
        try:
            post_trade_court(cfg, lg, record, args, store, provider)
        except DiscordError as e:
            send_review_note(lg, f"the trade court polls for {label} didn't all post: {e}")
    if not args.test:
        publish_board(store, lg, record["season"])


def publish_board(store: HistoryStore, lg: LeagueConfig, season: int) -> None:
    """The league's board.json on the history branch, which the Discord commands read."""
    try:
        data = board.build(store.records(lg.name, season), board.hidden_players(lg.pickem) if lg.pickem else {})
    except Exception as e:  # the commands' board must never stop a post from being saved and committed
        print(f"[{lg.name}] board.json not updated: {type(e).__name__}: {e}")
        return
    if data:
        write_json_atomic(store.root / slug(lg.name) / "board.json", {"league": lg.name, **data}, indent=1, ensure_ascii=False)


def post_next_polls(cfg: Config, lg: LeagueConfig, recap: dict, args, store: HistoryStore, provider) -> None:
    """Right after a recap, next week's polls, saved on next week's preview so its post quotes the same lines."""
    week, season = recap["week"] + 1, recap["season"]
    if week > provider.info().last_week:
        return
    label = label_for("preview", week)
    preview = store.load(lg.name, season, label) or {"league": lg.name, "league_id": str(lg.league_id), "platform": lg.platform,
                                                     "season": season, "report": "preview", "week": week, "label": label}
    if preview.get("pickem"):
        return
    preview["facts"] = preview.get("facts") or build_facts(provider, "preview", week, lg.context, lg.reminders,
                                                           dynasty=lg.is_dynasty(provider), league=lg)
    post_pickem(cfg, lg, preview, args, store, provider)


def post_pickem(cfg: Config, lg: LeagueConfig, record: dict, args, store: HistoryStore, provider) -> None:
    """One poll per matchup, open until the week's first kickoff; each is saved on the preview as soon as it posts."""
    polls = pickem.polls(record["facts"], record["week"])
    kicks = gameday.kickoffs(nfl_games(provider), provider.info().season, record["week"]) if polls else {}
    if not kicks:
        return
    first = min(kicks.values())
    hours = pickem.hours_open(first, datetime.now(timezone.utc))
    if hours < 1:
        print(f"[{lg.name}] no pick'em polls: the week's first game kicks off in under an hour")
        return
    record["pickem"] = {"first_kickoff": first.isoformat(), "hours": hours, "polls": []}
    for poll in polls:
        where = post_poll(lg.webhook_url(record["report"]), poll["question"], [pickem.answer(s) for s in poll["sides"]], hours,
                          cfg.discord_username, cfg.discord_avatar_url)
        record["pickem"]["polls"].append({"channel_id": where["channel_id"], "message_id": where["message_id"],
                                          "sides": [{**s, "answer_id": i} for s, i in zip(poll["sides"], where["answer_ids"], strict=True)]})
        if not args.test:
            store.save(record)
    print(f"[{lg.name}] posted {len(polls)} pick'em polls, open {hours}h")


def post_trade_court(cfg: Config, lg: LeagueConfig, recap: dict, args, store: HistoryStore, provider) -> None:
    """One poll per trade of the recap's week, each saved on the recap as soon as it posts so a retry skips the ones already out."""
    court = recap.get("trade_court") or {"hours": trade_court.HOURS, "polls": []}
    done = {p["key"] for p in court["polls"]}
    teams = {str(t.id): t.name for t in provider.teams()}
    for poll in trade_court.polls(provider.transactions(recap["week"]), teams, recap["week"]):
        if poll["key"] in done:
            continue
        answers = [trade_court.answer(s) for s in poll["sides"]] + [trade_court.EVEN]
        where = post_poll(lg.webhook_url(recap["report"]), poll["question"], answers, court["hours"], cfg.discord_username, cfg.discord_avatar_url)
        *side_ids, even_id = where["answer_ids"]
        court["polls"].append({"key": poll["key"], "channel_id": where["channel_id"], "message_id": where["message_id"], "even_answer_id": even_id,
                               "sides": [{**s, "answer_id": i} for s, i in zip(poll["sides"], side_ids, strict=True)]})
        recap["trade_court"] = court
        if not args.test:
            store.save(recap)
        print(f"[{lg.name}] posted a trade court poll, open {court['hours']}h")


def read_trade_court(lg: LeagueConfig, store: HistoryStore, provider, season: int, week: int, everything: bool) -> list[dict]:
    """The league's verdicts on the trades polled in earlier recaps: the latest recap's, or all of them."""
    token = os.environ.get("DISCORD_BOT_TOKEN")
    recaps = [r for r in store.records(lg.name, season) if r["report"] == "recap" and (r.get("week") or 0) < week
              and (r.get("trade_court") or {}).get("polls")]
    if not token or not recaps:
        return []
    names = {str(t.id): t.name for t in provider.teams()}
    out = []
    try:
        for r in recaps if everything else recaps[-1:]:
            for p in r["trade_court"]["polls"]:
                ids = [s["answer_id"] for s in p["sides"]] + [p["even_answer_id"]]
                if v := trade_court.verdict(p, poll_votes(token, p["channel_id"], p["message_id"], ids), names, r["week"]):
                    out.append(v)
    except DiscordError as e:
        print(f"[{lg.name}] trade court votes unavailable: {e}")
        return []
    return out


def add_trade_court(facts: dict, lg: LeagueConfig, store: HistoryStore, provider, season: int, week: int, report: str) -> None:
    """The recap reports the last recap's trade verdicts; Wrapped puts each trade's verdict next to its points."""
    verdicts = read_trade_court(lg, store, provider, season, week if report == "recap" else 10**6, report == "wrapped")
    if not verdicts:
        return
    if report == "wrapped":
        trade_court.attach(facts.get("trades") or [], verdicts)
    else:
        facts["trade_court"] = {"note": trade_court.NOTE, "verdicts": verdicts}


def read_reactions(lg: LeagueConfig, store: HistoryStore, season: int, week: int) -> dict | None:
    """What the league reacted to on its last posted recap, or None with no bot token, no saved message ids or no reactions."""
    token = os.environ.get("DISCORD_BOT_TOKEN")
    last = [r for r in store.records(lg.name, season) if r["report"] == "recap" and r.get("posted_at") and (r.get("week") or 0) < week
            and r.get("message_ids") and r.get("channel_id")]
    if not token or not last:
        return None
    chunks = messages_for(last[-1]["message"])
    if len(chunks) != len(last[-1]["message_ids"]):
        return None
    try:
        counts = [reaction_count(token, last[-1]["channel_id"], m) if m else 0 for m in last[-1]["message_ids"]]
    except DiscordError as e:
        print(f"[{lg.name}] reactions unavailable: {e}")
        return None
    return reactions.signal(chunks, counts)


def renamed_since_last_post(facts: dict, store: HistoryStore, league: str, season: int, report: str, week: int) -> list[dict]:
    """Renames since the last posted recap or preview, so each one is announced once."""
    here = sort_key(report, week)
    earlier = [r for r in store.records(league, season) if r["report"] in ("recap", "preview") and r.get("posted_at")
               and sort_key(r["report"], r.get("week")) < here and (r.get("facts") or {}).get("standings")]
    return rebrands(facts.get("standings") or [], earlier[-1]["facts"]["standings"]) if earlier else []


def add_callouts(facts: dict, lg: LeagueConfig, store: HistoryStore, season: int, week: int) -> str | None:
    """The /callout claims made since the last recap read them; returns when this read happened, for the next recap."""
    polls = ((store.load(lg.name, season, label_for("preview", week)) or {}).get("pickem") or {}).get("polls")
    token = os.environ.get("DISCORD_BOT_TOKEN")
    if not polls or not token:
        return None
    read_at = now()
    earlier = [r for r in store.records(lg.name, season) if r["report"] == "recap" and (r.get("week") or 0) < week]
    last = earlier[-1].get("callouts_read_at") or earlier[-1].get("written_at") if earlier else None
    since = datetime.fromisoformat(last) if last else datetime.now(timezone.utc) - timedelta(days=7)
    try:
        found = callouts.parse(channel_messages(token, polls[0]["channel_id"], callouts.snowflake(since)), bot_id(token))
    except DiscordError as e:
        print(f"[{lg.name}] callouts unavailable: {e}")
        return None
    if found:
        facts["callouts"] = {"note": callouts.NOTE, "claims": found}
    return read_at


def add_pickem(facts: dict, lg: LeagueConfig, store: HistoryStore, provider, season: int, week: int, report: str) -> None:
    """The week's pick'em votes, read back from Discord: who picked whom for a check-in, the scores and season table for a recap."""
    posted = (store.load(lg.name, season, label_for("preview", week)) or {}).get("pickem")
    token = os.environ.get("DISCORD_BOT_TOKEN")
    if not posted or not posted["polls"] or not token:
        return
    try:
        votes = [poll_votes(token, p["channel_id"], p["message_id"], [s["answer_id"] for s in p["sides"]]) for p in posted["polls"]]
    except DiscordError as e:
        print(f"[{lg.name}] pick'em votes unavailable: {e}")
        return
    if (strangers := pickem.unmatched(votes, lg.pickem)):
        print(f"[{lg.name}] pick'em votes from Discord users missing from config.yaml's pickem list: {', '.join(strangers)}")
    league_teams = provider.teams()
    teams = {str(t.id): t.name for t in league_teams}
    if report == "gameday":
        facts["pickem_picks"] = pickem.picks(posted, votes, lg.pickem, teams)
        return
    scores = {str(tid): side.score for tid, side in provider.lineups(week).items()}
    this_week = pickem.tally(posted, votes, lg.pickem, scores, teams)
    earlier = [r["facts"]["pickem"]["this_week"] for r in store.records(lg.name, season)
               if r["report"] == "recap" and (r.get("week") or 0) < week and "pickem" in (r.get("facts") or {})]
    facts["pickem"] = {"note": pickem.NOTE, "this_week": this_week, "season": pickem.leaderboard(earlier + [this_week], teams)}


def run_league(cfg: Config, lg: LeagueConfig, args, store: HistoryStore) -> None:
    if args.report in PRIVATE_REPORTS and os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"[{lg.name}] your {args.report} briefing only runs on your own computer; skipping")
        return
    if args.report in PRIVATE_REPORTS and not (args.dry_run or args.out_dir or lg.webhook_url(args.report)):
        print(f"[{lg.name}] no DISCORD_WEBHOOK_PERSONAL in .env; skipping your {args.report} briefing (or add --dry-run to just print it)")
        return
    check_webhook(lg, args, args.report)
    provider = make_provider(lg)
    if args.playoffs_after:
        rehearsed = dataclasses.replace(provider.info(), reg_season_weeks=args.playoffs_after,
                                        final_week=args.playoffs_after + max(1, (provider.info().playoff_teams - 1).bit_length()))
        provider.info = lambda: rehearsed
    if args.report == "dynasty" and not lg.is_dynasty(provider):
        print(f"[{lg.name}] not a dynasty league; skipping the dynasty outlook (set dynasty: true in config to force)")
        return
    year_round = args.report in ("draft", "dynasty", "wrapped")
    if not provider.info().in_season and not args.force and not args.backfill and not year_round:
        print(f"[{lg.name}] league is not in season; skipping (use --force to override)")
        return
    if not args.backfill:
        run_one(cfg, lg, args.report, args, store, provider)
        if args.report == "recap" and "wrapped" in lg.reports and season_over(provider, resolve_week(provider, "recap", args.week)):
            run_one(cfg, lg, "wrapped", args, store, provider)
        return

    jobs: list[tuple[str, int | None]] = []
    if not args.skip_draft and args.from_week is None:
        jobs.append(("draft", None))
    weeks = past_weeks(provider.info(), provider.schedule())
    weeks = [w for w in weeks if (args.from_week or 1) <= w <= (args.to_week or w)]
    jobs += [(args.report or "recap", w) for w in weeks]
    print(f"[{lg.name}] backfilling: {', '.join(r if w is None else f'week {w}' for r, w in jobs)}")
    for report, week in jobs:
        try:
            run_one(cfg, lg, report, args, store, provider, week)
        except LookupError as e:
            print(f"[{lg.name}] skipping {report}: {e}")


def in_parallel(argv: list[str], leagues: list[LeagueConfig]) -> int:
    rest, skip = [], False
    for a in argv:
        if skip or a == "--parallel" or a.startswith("--league="):
            skip = False
            continue
        if a == "--league":
            skip = True
            continue
        rest.append(a)
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    children = [subprocess.Popen([sys.executable, "-m", "fantasybot", *rest, "--league", lg.name], env=env) for lg in leagues]
    return 1 if any(c.wait() for c in children) else 0


def main(argv: list[str] | None = None) -> None:
    rest = sys.argv[1:] if argv is None else argv
    if rest[:1] == ["draft-live"]:
        from .draft_live import main as draft_live

        return draft_live(rest[1:])
    if rest[:1] == ["setup"]:
        from .setup import main as setup

        return setup(rest[1:])
    p = argparse.ArgumentParser(prog="fantasybot", description="Weekly fantasy league updates for Discord")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--league", default="all", help="league name from config, or 'all'")
    p.add_argument("--report", help="report type: recap, preview, gameday, draft, dynasty, wrapped, personal (matches prompts/<style>/<report>.md)")
    p.add_argument("--week", type=int, help="override the week (default: auto-detect)")
    p.add_argument("--day", type=date.fromisoformat, help="gameday only: the game day it is for, YYYY-MM-DD (default: the next one)")
    p.add_argument("--dry-run", action="store_true", help="print instead of posting")
    p.add_argument("--write-only", action="store_true", help="write the post and save it in the history, but don't post it (the overnight job: no Discord webhook needed)")
    p.add_argument("--parallel", action="store_true", help="with --write-only and several leagues: write each league in its own process, all at once")
    p.add_argument("--review-only", action="store_true", help="send the saved post to your private server (DISCORD_WEBHOOK_PERSONAL) ahead of the real post; no AI, no league webhook")
    p.add_argument("--post-only", action="store_true", help="post the text the write job saved, with no AI call and no data fetch (fails if nothing was saved)")
    p.add_argument("--test", action="store_true", help="post to your test server (DISCORD_WEBHOOK_TEST, else DISCORD_WEBHOOK_PERSONAL, in .env) instead of the league's channel; not marked as posted")
    p.add_argument("--no-llm", action="store_true", help="skip the AI writers (Claude and Gemini) and use the plain template")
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
    r = p.add_argument_group("rehearsal (see the playoff posts before the playoffs)")
    r.add_argument("--playoffs-after", type=int, metavar="WEEK",
                   help="pretend the regular season ended after WEEK; needs --test, --dry-run or --out-dir, and saves nothing to the history")
    h.add_argument("--if-missing", action="store_true", help="skip any league whose post is already written, even if the data changed since (the backup write runs)")
    args = p.parse_args(argv)
    if sum(map(bool, (args.write_only, args.post_only, args.review_only))) > 1:
        p.error("choose one of --write-only, --post-only and --review-only")
    if not args.report and not args.backfill:
        p.error("--report is required unless --backfill is used")
    if args.report and not re.fullmatch(r"[a-z0-9_-]{1,40}", args.report):
        p.error("--report must be a simple name like recap or preview (it maps to prompts/<report>.md)")

    if args.test:
        os.environ["FANTASYBOT_TEST"] = "1"
    cfg = load_config(args.config)
    budget.configure(cfg.limits)
    store = HistoryStore(args.history_dir or cfg.history_dir)
    if args.playoffs_after:
        if not (args.test or args.dry_run or args.out_dir) or args.write_only or args.post_only or args.parallel:
            p.error("--playoffs-after only works with --test, --dry-run or --out-dir, and not with --write-only, --post-only or --parallel")
        scratch = Path(tempfile.mkdtemp(prefix="rehearsal-")) / "history"
        if store.root.is_dir():
            shutil.copytree(store.root, scratch)
        store = HistoryStore(scratch)
    try:
        leagues = cfg.leagues if args.league == "all" else [cfg.league(args.league)]
    except LookupError as e:
        sys.exit(str(e))
    leagues = [lg for lg in leagues if args.league != "all" or args.backfill or args.report in lg.reports]
    if args.parallel and args.write_only and len(leagues) > 1:
        sys.exit(in_parallel(sys.argv[1:] if argv is None else argv, leagues))
    failures = 0
    for lg in leagues:
        try:
            run_league(cfg, lg, args, store)
        except SystemExit:
            raise
        except Exception as e:
            failures += 1
            print(f"[{lg.name}] failed: {friendly_error(e)}", file=sys.stderr)
    print(budget.summary())
    if failures:
        sys.exit(1)


if __name__ == "__main__":
    main()
