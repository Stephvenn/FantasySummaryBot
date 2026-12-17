"""Build a league's season notebook from every post it has had this season, for a league that started before the notebook existed."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import PRIVATE_REPORTS, Config, LeagueConfig, load_config
from .history import HistoryStore, sort_key
from .services import NOTEBOOK_MARK, split_notebook
from .writer.common import DATA_GUARD
from .writer.registry import WRITERS

SEED = ("You keep the season notebook for a fantasy league's Discord bot. The user message has the league's commissioner notes, then every post the bot "
        "wrote this season, oldest first. Write the notebook as it stands after the last post. Mark each pick right or wrong when a later post "
        "reports the result, and count every settled pick of the season in the pick record. Keep the season's biggest arcs, even from week 1. "
        "Where the commissioner notes differ from an older post (a changed punishment, a renamed bit), the notes win, and drop the old version. "
        "Output only the line `===NOTEBOOK===` and the notebook.\n")


def season_posts(store: HistoryStore, lg: LeagueConfig, season: int) -> list[dict]:
    """The posts the league actually saw this season, oldest first."""
    rows = [r for r in store.records(lg.name, season)
            if r.get("posted_at") and r.get("message") and r.get("writer") != "template" and r["report"] not in PRIVATE_REPORTS]
    return sorted(rows, key=lambda r: sort_key(r["report"], r.get("week"), r.get("day")))


def seed(cfg: Config, lg: LeagueConfig, store: HistoryStore, writer: str) -> tuple[dict, str]:
    """(the latest posted record, the notebook written from the whole season's posts)."""
    posts = season_posts(store, lg, lg.resolved_season())
    if not posts:
        raise LookupError(f"{lg.name} has no posted posts this season")
    guide = (Path(cfg.prompt_dir) / "_notebook.md").read_text()
    user = f"Commissioner notes:\n{lg.context or '(none)'}\n\n" + "\n\n".join(f"### {r['label']}\n{r['message']}" for r in posts)
    raw = WRITERS[writer].write(SEED + guide + DATA_GUARD, user, cfg.model_for(writer), cfg.temperature)
    notebook = split_notebook(raw if NOTEBOOK_MARK in raw else NOTEBOOK_MARK + raw)[1]
    if not notebook:
        raise RuntimeError(f"{writer} returned an empty notebook")
    return posts[-1], notebook


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="fantasybot.notebook", description=__doc__)
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--league", required=True, help="league name from config")
    p.add_argument("--history-dir", help="where reports are saved (default: history, or history.dir in config)")
    p.add_argument("--dry-run", action="store_true", help="print the notebook without saving it")
    args = p.parse_args(argv)
    cfg = load_config(args.config)
    lg = cfg.league(args.league)
    store = HistoryStore(args.history_dir or cfg.history_dir)
    writer = next((w for w in cfg.writers if WRITERS[w].available()), None)
    if not writer:
        sys.exit("no AI writer is set up on this machine")
    record, notebook = seed(cfg, lg, store, writer)
    print(f"[{lg.name}] notebook as of {record['label']} ({len(notebook)} chars):\n{notebook}")
    if not args.dry_run:
        store.save({**record, "notebook": notebook})
        print(f"[{lg.name}] saved on {record['label']}")


if __name__ == "__main__":
    main()
