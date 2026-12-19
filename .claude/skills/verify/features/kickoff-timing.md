# Kickoff timing

Members get last week's recap Tuesday at 16:00 UTC, the preview at 10am Eastern on the day of the week's first kickoff and, in the playoffs, each game-day check-in at 10am Eastern on its day (each an hour before kickoff instead when that is earlier, `post_time`). The timing check decides whether a scheduled run writes, posts, or does nothing.

## Sub-features

- `kt-preview` writes the preview from 20 hours before its post time (no earlier than Tuesday 12:00 UTC, when the week starts) and keeps retrying until 12 hours after it, then gives up. It posts at its post time, and never after kickoff.
- `kt-gameday` writes each game-day post within 12 hours of posting, once the previous game day is over (its last kickoff plus 4 hours), and stops writing at kickoff. It posts at its post time. The week's first game day never gets one, and game days are checked only when the preview has nothing to do.
- `kt-recap` writes the latest finished week's recap from Tuesday 06:00 UTC (`nfl_games_end`) and posts it at 16:00 UTC (`RECAP_POST`), or at once when a late check finds it written after that. It does neither once the next week's first game has kicked off, and it is checked only when the preview and the game day have nothing to do.
- `kt-outlook` (`--outlook-day [STARTED]`) prints the first Wednesday a dynasty-outlook run belongs to, counting back from when it started, or nothing. write.yml, post.yml and review.yml use it instead of the run's own date.
- `kt-states` covers football leagues with `preview`, `gameday` or `recap` in their `reports` that haven't saved `season-wrapped` (a recap already saved still counts after Wrapped is saved); a game-day post also needs the league's latest saved record to show it is past `regular_season_weeks`. Posted leagues are counted but not acted on.

## How to get to it (user POV)

- Workflow *Recap, preview and game-day posts (timed)*, which runs this check on a schedule; its log shows the decision line.

## Driving it with fb

Preconditions:

- Baseline preconditions hold. For a meaningful decision, `history/` holds the `history` branch (`git worktree add history origin/history` or a clone of that branch); without it every preview counts as missing (the week-14 line then ends in `gave up writing (…)`) and no league counts as being in the playoffs, so the game-day part always says `no league wants one`.
- The NFL schedule comes from nflverse on `github.com`, cached in `.cache/` for 20 hours. Without it the check falls back to Wednesday 16:00 UTC, the line says `(schedule unavailable: assuming an early Wednesday kickoff)`, and stdout gets an extra `[kickoff] schedule unavailable: …` line.

- **Decision now.** Run `fb kickoff timing`. Exit code `0`; `stdout.txt` has one decision line (week, first kickoff, write and post times, which leagues; when nothing acts, the preview, game-day and recap reasons joined by ` | `) and a dict with `write`, `post`, `report`, `day`, `week`, `post_at` and `kickoff`. `post_at` is the post time minus 2 minutes, in epoch seconds. On Wednesday 2026-12-16 with the real history it read `week 15: …; too early to write (…) | week 15 game day Sat Dec 19: …; too early to write (…) | week 14 recap: next kickoff Fri Dec 18 01:15 UTC; write from Tue 06:00, post at Tue 16:00 UTC; all posted`.
- **A known moment.** For a fixed time, run `.venv/bin/python -m pytest tests/test_kickoff.py tests/test_gameday.py -q`; those tests pin the decisions for known schedules.

## Gotchas

- The check reads the clock: the same command gives a different answer an hour later.
- It never writes or posts. `post: true` only means the post time is within 5.5 hours; the workflow's `wait` job sleeps until the post time and refuses to post once the next games have kicked off, and its `write` and `post` jobs do the work. `fb` runs none of them.
- Off-season (from 9 days before the season's first Thursday, and after week 18) the line says `the <season> NFL season isn't on`, with an empty `week` and `post_at` `0`.
