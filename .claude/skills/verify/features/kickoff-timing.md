# Kickoff timing

Members get the preview an hour before the week's first kickoff and, in the playoffs, each game-day check-in an hour before that day's first kickoff. The timing check decides whether a scheduled run writes, posts, or does nothing.

## Sub-features

- `kt-preview` writes the preview from 20 hours before the first kickoff (no earlier than Tuesday 12:00 UTC, when the week starts) and keeps retrying until 12 hours after it, then gives up. It posts an hour before kickoff, and never after kickoff.
- `kt-gameday` writes each game-day post within 12 hours of posting, once the previous game day is over (its last kickoff plus 4 hours), and stops writing at kickoff. It posts an hour before kickoff. The week's first game day never gets one, and game days are checked only when the preview has nothing to do.
- `kt-states` covers football leagues with `preview` or `gameday` in their `reports` that haven't saved `season-wrapped`; a game-day post also needs the league's latest saved record to show it is past `regular_season_weeks`. Posted leagues are counted but not acted on.

## How to get to it (user POV)

- Workflow *Preview and game-day posts (timed to kickoff)*, which runs this check on a schedule; its log shows the decision line.

## Driving it with fb

Preconditions:

- Baseline preconditions hold. For a meaningful decision, `history/` holds the `history` branch (`git worktree add history origin/history` or a clone of that branch); without it every preview counts as missing (the week-14 line then ends in `gave up writing (…)`) and no league counts as being in the playoffs, so the game-day half always says `no league wants a game-day post`.
- The NFL schedule comes from nflverse on `github.com`, cached in `.cache/` for 20 hours. Without it the check falls back to Thursday 17:00 UTC, the line says `(schedule unavailable: the usual Thursday timing)`, and stdout gets an extra `[kickoff] schedule unavailable: …` line.

- **Decision now.** Run `fb kickoff timing`. Exit code `0`; `stdout.txt` has one decision line (week, first kickoff, write and post times, which leagues; when neither the preview nor the game day acts, the two reasons joined by ` | `) and a dict with `write`, `post`, `report`, `day`, `week`, `post_at` and `kickoff`. `post_at` is the post time minus 2 minutes, in epoch seconds. On Monday 2026-12-14 with the real history it read `…; every preview is already posted | week 14 game day Mon Dec 14: first kickoff 01:15 UTC; no league wants a game-day post`.
- **A known moment.** For a fixed time, run `.venv/bin/python -m pytest tests/test_kickoff.py tests/test_gameday.py -q`; those tests pin the decisions for known schedules.

## Gotchas

- The check reads the clock: the same command gives a different answer an hour later.
- It never writes or posts. `post: true` only means the post time is within 5.5 hours; the workflow's `wait` job sleeps until the post time and refuses to post once the first game has kicked off, and its `write` and `post` jobs do the work. `fb` runs none of them.
- Off-season (from 9 days before the season's first Thursday, and after week 18) the line says `the <season> NFL season isn't on`, with an empty `week` and `post_at` `0`.
