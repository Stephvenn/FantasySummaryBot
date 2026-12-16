# Game-day check-in

In the playoffs, at 10am Eastern on each game day after the week's first (an hour before kickoff if that's earlier), members get a check-in: where every bracket game stands, how the last game day moved it, the NFL game to watch, lineup alarms, title odds and, on the last game day, what the trailing team needs.

## Sub-features

- `gd-standing` gives points banked by the day's first kickoff, starters left, projected finish and chance to win.
- `gd-moved` compares the chance before and after the previous game day, with the biggest movers.
- `gd-watch` picks the NFL game with the most at stake.
- `gd-alarms` lists starters still to play who are out, doubtful or questionable, with no game, or empty slots.
- `gd-cliffhanger` gives every game `needs` (behind by, needs from players left) or `decided` on every game day; the writer makes it the cliffhanger on the last one.
- `gd-table` fills `{{GAMEDAY_TABLE}}` and `{{ODDS_TABLE}}`.

## How to get to it (user POV)

- The scheduled post on each later game day of a playoff week (every NFL game day after the week's first, whatever the weekday). It only goes to leagues with `gameday` in their `reports` whose saved history shows they are past the regular season.
- A manual run: workflow *Write and post now (manual)*, report `gameday`, with `day`.

## Driving it with fb

Preconditions:

- Baseline preconditions hold. The week must be a playoff week, or a rehearsal with `--playoffs-after`.

- **Sunday facts.** Run `fb run gd-sun -- --report gameday --league "7G ESPN Fantasy Football" --week 14 --day 2026-12-13 --playoffs-after 13 --no-llm --dump-facts`. The facts have `day.name: Sunday` and `matchups`, each with `chance_to_win_pct` adding to 100 and `chance_to_win_pct_before_last_game_day`.
- **Monday cliffhanger.** Run the same with `--day 2026-12-14`. `day.is_last_game_day` is `true`, and each game has `decided` or `needs`; `needs.behind_by` equals the gap between the two `points_so_far` shown.
- **Table.** The post has `## 📍 Where It Stands` with one block per game, headed `Playoffs · Round N` or `Toilet Bowl · Round N` (the ESPN league plays both). Each line is `name points N left pct`; the last column reads `won`/`lost` once a game is decided, and `>99%`/`<1%` at the ends. The `--no-llm` template adds `# ⏱️ <Day> Check-In`, `## 🚨 Lineup Alarms` (only when there are alarms) and `## 🏆 Title Odds` with title and last-place odds.
- **Skips.** Run with the week's first game day (`--day` of the Thursday game). Exit code `0` and `stdout.txt` says `no game-day post: the week's first game day has the preview`.

## Gotchas

- The banked points depend on the day, not on when the run happens: `points_so_far` counts only games that kicked off before that day's first kickoff, and a different value on a rerun is a bug. Injury status and projections are live, so `players_left`, `lineup_alarms`, `projected_final` and the chances can change between reruns of a past day.
- A regular-season week without `--playoffs-after` is skipped on purpose (`game-day posts are for the playoffs`).
- The NFL schedule comes from nflverse on `github.com`, cached in `.cache/` for 20 hours. With no fresh copy and no `github.com`, a `--report gameday` run fails with exit code `1` (the scheduler instead treats it as no game days).
- These recipes are rehearsals (`--playoffs-after`), which save to a temporary history inside the run's scratch; `fb` copies those records into `records/`.
