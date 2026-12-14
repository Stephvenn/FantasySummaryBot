# Kickoff timing

Members get the preview an hour before the week's first kickoff and, in the playoffs, each game-day check-in an hour before that day's first kickoff. The timing check decides whether a scheduled run writes, posts, or does nothing.

## Sub-features

- `kt-preview` writes the preview about 20 hours before the first kickoff and posts it an hour before.
- `kt-gameday` writes each game-day post within 12 hours of posting, once the previous game day is over, and posts it an hour before kickoff.
- `kt-states` covers only leagues whose post is missing or written, and only playoff leagues for game days.

## How to get to it (user POV)

- Workflow *Preview and game-day posts (timed to kickoff)*, which runs this check on a schedule; its log shows the decision line.

## Driving it with fb

Preconditions:

- Baseline preconditions hold. For a meaningful decision, `history/` holds the `history` branch (`git worktree add history origin/history` or a clone of that branch); without it every post counts as missing.

- **Decision now.** Run `fb kickoff timing`. Exit code `0`; `stdout.txt` has one decision line (week, first kickoff, write and post times, which leagues) and a dict with `write`, `post`, `report`, `day`, `week`, `post_at` and `kickoff`.
- **A known moment.** For a fixed time, run `.venv/bin/python -m pytest tests/test_kickoff.py tests/test_gameday.py -q`; those tests pin the decisions for known schedules.

## Gotchas

- The check reads the clock: the same command gives a different answer an hour later.
- It never posts. Posting happens in the workflow's post job, which `fb` doesn't run.
