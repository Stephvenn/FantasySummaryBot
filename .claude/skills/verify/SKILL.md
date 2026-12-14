---
name: verify
description: Drive FantasySummaryBot's real CLI (python -m fantasybot) against the live ESPN or Sleeper leagues to prove a change to the weekly recap, preview, playoff game-day check-in, brackets or kickoff timing works. History stays isolated per run and the facts, posts and saved records are kept as evidence. Use it after changing anything under src/fantasybot or prompts/, before saying a post looks right.
---

# Verify FantasySummaryBot

The bot is a CLI. A run fetches a league's data, builds a facts JSON, has an AI writer (the `claude` CLI) turn it into a Discord post, fills in the `{{...}}` tables, saves a record to the history store and sends the post. There is no server to keep alive: each verification is one CLI run, wrapped by the helper `.claude/skills/verify/fb`, which isolates history and keeps the evidence.

Read [features/README.md](features/README.md), then the feature file for what you changed.

## Launch

Once per checkout, from the repository root:

```bash
.claude/skills/verify/fb setup
```

It creates `.venv` if it is missing and installs `requirements-dev.txt`. Ready means it prints `ready: Python 3.x, fantasybot imports`.

## Doctor

```bash
.claude/skills/verify/fb doctor
```

Read-only. It reports the Python version, the leagues in `config.yaml`, the branch and commit, whether `ESPN_S2`/`ESPN_SWID` are set (never their values), whether the `claude` writer is on `PATH`, whether a test webhook is set, and which hosts the network reaches (ESPN, Sleeper, GitHub for the nflverse data, Discord). It ends with `doctor: usable` or `doctor: NOT usable`. A host line marked `BAD` limits which journeys can run (see Gotchas in the feature files), but doesn't make the instance unusable. Run it first, and again whenever a run fails in a way you don't understand.

## Drive

```bash
.claude/skills/verify/fb run <name> -- <python -m fantasybot args...>
```

- `fb` adds `--history-dir <run>/scratch/history`, so a run never reads or writes the real history store, and points `TMPDIR` at `<run>/scratch/tmp`, so temporary files (a rehearsal's own history store included) go away with the run's scratch. It refuses `--history-dir`, `--out-dir`, `--write-only`, `--post-only`, `--review-only`, `--repost` and `--parallel`.
- With neither `--dry-run` nor `--test`, `fb` adds `--out-dir <run>/evidence/posts`: the post is saved as a file and nothing is sent.
- `--test` posts to the user's test server (`DISCORD_WEBHOOK_TEST`, else `DISCORD_WEBHOOK_PERSONAL`). Use it only when the user asked for posts in their test server.
- Add `--dump-facts` to keep the facts JSON as evidence. Add `--no-llm` for a fast run with the plain template (no AI call); drop it to verify the writer and editor.
- Always name the league (`--league "7G ESPN Fantasy Football"`); the default `all` also runs the basketball league.

Timing checks use a copy of the real history store. Without one (`git worktree add history origin/history` makes it; `git worktree remove history` undoes it) every preview counts as missing, so check it exists first:

```bash
.claude/skills/verify/fb kickoff <name>
```

## Evidence

Each run writes `.verify/runs/<UTC time>-<name>/evidence/` (git-ignored):

- `command.txt`, `stdout.txt`, `stderr.txt`, `exit_code`: the exact command and what it printed.
- `facts-<n>-<platform>-<report>-w<week>.json`: each `--dump-facts` block, one per league.
- `posts/<league>/<label>.md`: the finished post, tables filled in.
- `records/<league>/<season>/<label>.json`: the history record the run saved, including a `--playoffs-after` rehearsal's, which goes to its own temporary store.
- `history_check.txt`: a digest of the real `history/` before and after. They must match.

Proof standards:
- Drive the real CLI path a scheduled run takes, not internal functions. Unit tests (`.venv/bin/python -m pytest`) are a separate check, not a proof.
- Prove the behavior in the facts JSON (what the writer is told) and in the post (what readers see). A post can be right by luck when the facts are wrong.
- A side effect is proven by its file: the saved record, the post file, the unchanged history digest. `--dry-run` still saves a history record, which is why `fb` always isolates history.
- An AI-written post varies run to run. Judge it against the facts, not against an earlier post.

## Cleanup

```bash
.claude/skills/verify/fb cleanup              # every run
.claude/skills/verify/fb cleanup <run-dir>    # one run
```

It deletes each run's `scratch/` (the isolated history and temp files) and keeps `evidence/`. Runs leave no processes behind. `.cache/` holds API responses for finished weeks; it is shared, safe to keep, and only deleted when a stale cache is the suspect.

## Helpers

- `.claude/skills/verify/fb`: setup, doctor, run, kickoff, cleanup, as above. `fb` with no arguments prints its usage.
