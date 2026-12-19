# FantasySummaryBot

Automatic weekly fantasy league posts for Discord: recaps, previews, awards, a "Hall of Shame" for lineup blunders, roster-move verdicts, standings with playoff odds, and running storylines. It works with **ESPN** and **Sleeper**, is built for football, and also handles basketball, baseball and hockey leagues. You can catch up on a season already in progress by backfilling a draft recap and a recap for every week played so far.

**Cost: $0.** It runs on GitHub Actions' free minutes and posts through a Discord webhook. The writing is done by Claude (through Claude Code on your existing Claude subscription), by Google Gemini's free tier, or by a plain built-in template. No server or bot hosting needed.

```
ESPN / Sleeper ─▶ stats, odds, banter facts (Python) ─▶ AI writes the post ─▶ tables inserted ─▶ Discord
                         ▲                                                          │
                         └──────────── history: trends + earlier posts ◀────────────┘
```

All numbers are computed in code. The AI only turns them into prose, and tables are drawn by code, so scores and odds are always exact.

## Setup (about 10 minutes)

**Easiest path, no terminal needed:** open the [setup page](https://stephvenn.github.io/FantasySummaryBot/setup/) (or `docs/setup/index.html` from a download of this repo). It walks you through copying the repo to your own GitHub account, writes `config.yaml` for your one league, and lists the secrets to add, one step at a time. Everything stays in your browser. The manual steps below are for people who prefer them or have several leagues.

1. **Discord webhook:** in Discord, open Channel settings → Integrations → Webhooks → New Webhook, then copy the URL.
2. **An AI writer.** Pick one or both; the bot uses the first one that's set up (see `writer.provider` in `config.yaml`):
   - **Claude (recommended):** with a Claude Pro/Max plan, run `claude setup-token` in a terminal and copy the token it prints. Locally, your normal Claude Code login works with no token.
   - **Gemini (free):** create a key at https://aistudio.google.com/apikey.
3. **Find your league ID:**
   - Sleeper: the number in `sleeper.com/leagues/<ID>/...`. Sleeper gives a league a new ID each season.
   - ESPN: `leagueId=<ID>` in the league URL.
4. **ESPN private leagues only:** on fantasy.espn.com, open your browser's dev tools, go to Application → Cookies, and copy the `espn_s2` and `SWID` values.
5. **Add GitHub secrets:** in the repo, go to Settings → Secrets and variables → Actions → New repository secret. Writing and posting are separate workflows and each only sees the secrets it needs (see [Schedule](#schedule)):
   - one `DISCORD_WEBHOOK_<LEAGUE_NAME>` per league (see below), or `DISCORD_WEBHOOK_URL` when you have a single league: used only by the post workflow
   - `CLAUDE_CODE_OAUTH_TOKEN` and/or `GEMINI_API_KEY`: used only by the write workflow
   - `ESPN_S2` and `ESPN_SWID` (ESPN private leagues only): used by both
   - `LEAGUE_PRIVATE` and `PICKEM_ID_KEY` (pick'em only): see [Private league settings](#private-league-settings)
6. **Edit [config.yaml](config.yaml):** set `platform`, `league_id` and `sport`, and optionally add `context` (inside jokes, rivalries) and `reminders`. For a new league, `fantasybot setup` does this step and the workflow lines for you (see [Adding a league](#adding-a-league)).
7. **Test it:** go to Actions → Write and post now (manual) → Run workflow, leaving **dry_run** checked. The post appears in the run log. Run it again unchecked to post for real.

## Multiple leagues

You can add as many leagues as you like, and mix ESPN and Sleeper. Add one entry per league under `leagues:` in `config.yaml`. Every scheduled run then posts for each league whose `reports:` list includes that report.

- **Leagues are kept strictly separate.** With more than one league, each needs its own channel and its own `DISCORD_WEBHOOK_<LEAGUE_NAME>` secret. `DISCORD_WEBHOOK_URL` is only used when there is a single league, so a missing secret fails loudly instead of posting into another league's channel. League names can't be `Personal`, `Test` or `URL`, or start with `Personal`, and no two can share a secret name, history folder or league id. A league's saved history is tied to its platform and league id, so renaming a league onto a different one is refused.
- **Setting up a channel per league:** create a webhook in each channel, then add a secret named `DISCORD_WEBHOOK_<LEAGUE_NAME>`. The league name is uppercased, with spaces and dashes turned into underscores, so `7G Dynasty League` becomes `DISCORD_WEBHOOK_7G_DYNASTY_LEAGUE`. Then add a matching line to the workflow's `Run` step. GitHub only gives a workflow the secrets it names explicitly.
- **ESPN leagues under different ESPN accounts:** use `ESPN_S2_<LEAGUE_NAME>` and `ESPN_SWID_<LEAGUE_NAME>` the same way.

## Private league settings

This repo is public, so the pick'em's Discord user ids stay out of it. A league's `pickem` (weekly pick'em polls: Discord user id -> team id on the platform, an ESPN team number or a Sleeper roster id) goes in `private.yaml` next to `config.yaml`, which git ignores. It is keyed by the exact league name, and only `pickem` is allowed:

```yaml
7G Dynasty League:
  pickem:
    "7171c0343a7e05edb475900d751670b5": 3  # bennthebean (Discord Developer Mode: right-click a member > Copy User ID)
```

- **Locally**, the bot reads `private.yaml` by itself.
- **On GitHub**, the same text is the `LEAGUE_PRIVATE` secret: `gh secret set LEAGUE_PRIVATE < private.yaml`. If both exist, the secret wins. Only the write, post and manual workflows get it, because only they read the pick'em. Each league sees only its own entry, a league name that isn't in `config.yaml` is an error, and a league that sets `pickem` in both places is refused. A fork can still put `pickem` straight in `config.yaml`.
- **The commands' board.** `board.json` on the `history` branch is public too, so it lists players by a keyed hash of their Discord id, not the id. The key is the `PICKEM_ID_KEY` secret (any long random string, for example `python -c "import secrets; print(secrets.token_hex(32))"`), set on GitHub (`gh secret set PICKEM_ID_KEY`) and on the Worker, with the same value. Without it on GitHub, `board.json` leaves out its players and `/balance` and `/mypicks` don't know anyone.
- **The Worker.** After setting the secret on GitHub, run `npx wrangler secret put PICKEM_ID_KEY` and then `npx wrangler deploy` in `worker/`. Boards built before the change still list raw ids, and the Worker accepts those until the next save rebuilds them.
- Ids already committed to the `history` branch's older `board.json` files stay in that branch's git history.

## Adding a league

```bash
.venv/bin/fantasybot setup
```

It asks for the platform, sport, league id and a short name, then looks the league up to check it exists (Sleeper's public API, or ESPN with the `ESPN_S2` and `ESPN_SWID` cookies from `.env` if the league is private). You can give any answer up front: `--platform`, `--sport`, `--league-id`, `--name`.

- **config.yaml:** it adds the league at the end of the `leagues:` list by editing the text, so every comment stays. It shows the diff and asks before writing.
- **Names:** the same rules as at startup apply. A name can't be `Personal`, `Test` or `URL`, or start with `Personal`, and can't share a secret name, history folder or league with another league. A bad name is asked for again.
- **Secrets:** it prints the GitHub secret to create (`DISCORD_WEBHOOK_<NAME>`, plus `ESPN_S2_<NAME>` and `ESPN_SWID_<NAME>` if you say the league is on a different ESPN account) and the `.env` line for your own computer.
- **Workflows:** it shows the lines to add to the `Run` step of `post.yml` and `manual.yml` and offers to add them, with a diff first. Lines already there are left alone.
- **Not covered:** it doesn't create the secrets (GitHub does that), and `reports:` starts as `[recap, preview]`; add the others in `config.yaml`.

## Schedule

Writing and posting are two separate GitHub workflows, so the AI work happens overnight and the posts go out at the usual times:

| Workflow | When (UTC) | What it does |
|---|---|---|
| [write.yml](.github/workflows/write.yml) | The first Wed 05:03 UTC (dynasty outlook), just after midnight EST; otherwise when preview.yml calls it | Writes the recap, dynasty outlook, preview or game-day post with the AI and saves it on the `history` branch. It holds the AI token and no Discord secrets. About 3 to 5 minutes per post. |
| [post.yml](.github/workflows/post.yml) | First Wed 22:00 UTC, or right after a late dynasty write finishes; otherwise when preview.yml calls it | Sends the saved text to Discord. No AI, no Node, about a minute of runner time. It holds the Discord webhooks and no AI token. |
| [preview.yml](.github/workflows/preview.yml) | Hourly on Tuesday, every 3 hours Tue–Thu, and hourly on Wed–Fri afternoons and evenings (UTC); hourly Fri–Mon in December and January | Times the football recap, preview and, in the playoffs, each game-day post (see below): checks whether it's time, then calls the write, review and post workflows. A check that finds nothing to do is about a minute of runner time. |
| [manual.yml](.github/workflows/manual.yml) | When you click Run | Writes and posts in one go: backfills, a one-off post, or a dry run printed in the log. |

Why two: the AI calls count against your Claude plan's usage limits (they reset on a rolling window), so running them overnight keeps them out of your daytime limit. A third workflow, [review.yml](.github/workflows/review.yml), sends each saved post to your private server the moment the write finishes. GitHub often starts scheduled jobs hours late, so the football posts don't hang on any one scheduled run: every preview.yml check works out from the saved posts what is due and does it. It also keeps the GitHub Actions minutes small and means the Discord secrets and the AI token never sit in the same job.

| Post | Written | Posted |
|---|---|---|
| `recap`: scoreboard, awards, Hall of Shame, storylines, luck and schedule chart, moves, standings & playoff odds, next week | At the first check after Monday night's game (Tue 06:00 UTC on) | Tue 16:00 UTC (11am EST, fixed), or at the first check after that |
| `preview`: matchups, game of the week, injured starters, playoff stakes, reminders | From 2 hours before it posts | 2 hours before the week's first kickoff |
| `gameday`: playoff check-in (see [Game-day posts](#game-day-posts-playoffs)) | Within 12 hours of posting, once the previous game day is over | 10am Eastern on each later game day (an hour before kickoff if that's earlier), playoffs only |
| `dynasty`: Dynasty Outlook (dynasty leagues only, see below) | First Wed 05:03 UTC | First Wed 22:00 |
| `wrapped`: the season in review (see [Season Wrapped](#season-wrapped)) | With the championship recap | With the championship recap |

- **A post saved but not yet sent:** the post workflow sends exactly what was saved. If nothing was saved (the write job failed, or the AI hit its limit), the post job fails loudly and sends nothing. It never writes live or falls back to a plain list. To retry: run `write.yml` manually with the same report, then `post.yml`.
- **If the AI is unavailable:** nothing is posted by default (`writer.fallback: skip` in `config.yaml`). Set `fallback: template` to allow the plain list of results instead.
- **Locally:** `--write-only` saves a post without sending it (no webhook needed) and `--post-only` sends the saved text.
- **The preview follows the first kickoff.** It posts 2 hours before the week's first kickoff, so it carries the latest injury news, and it is written from 2 hours before that, so at least one hourly check lands in time. Next week's pick'em polls don't wait for it: they post right after the recap, and the preview quotes the lines the polls locked. Kickoff times come from the nflverse schedule; if it can't be read, the bot assumes a Thursday noon Eastern kickoff and posts at 10am. Writing starts no earlier than the Tuesday after Monday night, so in a week with a Wednesday game the preview can come before that week's waivers have run. A write that fails is retried at the next check, until 12 hours after the first kickoff. The times are set in [kickoff.py](src/fantasybot/kickoff.py) (`PREVIEW_LEAD`, `WRITE_LEAD`, `MORNING_POST`), and this covers football leagues only.
- **The recap waits for the week, not for a weekday run.** Any check from Tuesday 06:00 UTC writes last week's recap if it's missing, and any check from 10:30 UTC on posts it at 16:00 UTC (or at once, if that has passed). A recap that still hasn't gone out when the next week's first game kicks off is skipped. The post time is `RECAP_POST` in [kickoff.py](src/fantasybot/kickoff.py).
- **GitHub drops or delays most scheduled runs.** The preview checks run hourly near the post time, and any check in the 5½ hours before it waits on its runner for the minute (`WAIT_MAX`), so a single check that lands in that window is enough. A preview is never posted once the first game has kicked off: if no check ran in time, that week's preview is skipped (post it by hand with `post.yml` if you still want it).
- To change the other times, edit the `cron` lines. Leagues that are out of season are skipped automatically.

## What goes in a post

- **Recap extras:**
  - **Fraud alert:** a team that won only because it drew the week's lowest scorer, and would have lost to every other team. It is strict, so it only shows up some weeks.
  - **Luck and schedule chart:** every team's luck (wins vs the wins an average schedule gives) as a bar, plus how tough its schedule has been and still is, ranked.
  - **The wire had answers (football):** obscure free agents, on no roster in the league, whose score would have flipped a team's loss. It is a running joke; it only states what the player scored.
  - **Lineup efficiency, records watch and a luck rating** are covered above.
- **Roster-move analysis (football):** the recap and preview don't just list adds and drops. Each move arrives with the team's window, needs, strengths and roster age, and the players' positions and ages (no values), so the writer can say what a move means: does it fill a need, fit the window, make the team younger or older, was the FAAB bid big. Defense and kicker shuffles and bench churn are skipped.
- **Fact-checking:** after the writer finishes, a second AI pass (an editor, not a writer) reads the post next to the data and fixes or removes only what the data doesn't support: invented reasons, plays, byes, backstory, wrong numbers, or the wrong team attached to a fact. The same call fixes whatever the code checks flagged in the draft (numbers not in the data, banned words, broken league rules), and it returns only exact find-and-replace edits, not a new copy of the post. An edit is skipped unless its text appears in the post exactly once, and the result is rejected if it drops a table or a heading or shrinks the post by a third. If a check still fails, one more editor round runs. Code checks catch streaks, records, "luckiest" and similar claims, and words for things the data can't know (byes, weather, touchdowns). Analysis, jokes and opinions are allowed. A post usually takes two Claude calls, the draft and the editor, about 30 to 50 seconds in all.
- **Neutral writer:** the writer is told it doesn't know which team is yours or who built the bot, and to treat every team the same. `my_team` is only used by your private tools, never in a league post.
- **Power rankings and playoff odds (football):** power rank blends all-play record (35%), season scoring average (20%), the last three weeks (15%) and current roster strength (30%), after putting each on the same scale so the weights mean what they say; roster strength is averaged over the weeks left. Playoff odds simulate the rest of the season 10,000 times with each team's expected score set 75% by its scoring history and 25% by its current roster. Roster strength is the best lineup the team could field this week, from the projection model's points per game, with injured players and bye weeks removed (a short-term injury's effect halves each week) and trades and pickups counted at once. It uses projected points, never trade values, and is skipped for basketball and look-back reports. The 25% weight is a prior, not a tuned value: on about 90 finished team-weeks a blend beat history alone by only ~2%, so history keeps most of the say.
- **Tables:** scoreboard, matchups, and standings showing record, points, power rank with ▲▼ movement, and playoff odds. Discord doesn't render markdown tables, so these are monospace code blocks, sized to fit a phone in portrait (under 38 columns), with names shortened to fit.
- **Banter facts** the AI is told to use:
  - lineup blunders, including "lost by 4 while X scored 22 on the bench";
  - what decided each game (one player carrying it, a would-have-won lineup swap, a bust against projection, a heartbreaker under 3 points);
  - roster moves that backfired ("dropped X, who scored 24 for a rival");
  - the biggest upset, bad beat and lucky win.
- **Not included: real-game plays.** Fantasy APIs don't include play-by-play, so the AI is told never to invent specifics like called-back touchdowns.
- **Playoff alerts:** when a team clinches a playoff spot or the #1 seed, or is eliminated, the recap opens with it. These are checked mathematically (every remaining result, with ties going against the team), not by simulation, so they're certain. The standings mark them ✓ (clinched), ✓1 (#1 seed) and ✗ (eliminated).
- **Number check:** if the AI quotes a score or average that isn't in the data, it's asked once to fix it before posting.
- **Roster moves land in the week they happened.** Moves are matched to NFL game weeks (Tuesday to Tuesday) by timestamp, so a trade made the Tuesday after week 2 shows up in week 3. Traded draft picks are included.

## Playoffs in the recap and preview (football)

From the last regular-season recap on, the recap and preview follow the brackets the bot builds from the final regular-season standings (a fixed bracket, top seeds on byes, no reseeding), not the platform's own matchups:

- **Only bracket games:** in a playoff week the scoreboard, matchups, awards and lineup roasts cover only playoff and Toilet Bowl games, each labelled with its round (Quarterfinals, Semifinals, Championship). ESPN's and Sleeper's consolation games are left out, and teams on a bye are named as resting.
- **The Bracket** replaces the standings section: the bracket round by round (`{{BRACKET_TABLE}}`) and each team's title odds (`{{ODDS_TABLE}}`), from 20,000 simulations of the rest of the bracket using each team's regular-season scoring.
- **The last regular-season recap** keeps the standings and adds the bracket: seeds, byes, the first-round games and the title odds.
- **A post never sees a later week:** the bracket uses scores through the week the post is about, so a rerun or a late write says the same thing.
- **Rookie draft order (dynasty):** set `draft_lottery: true` and the posts show next season's rookie draft from the last regular-season recap on: the teams that missed the playoffs are in a lottery for the top picks (the bot never guesses the draw), the champion picks last, and the other playoff teams pick in between, worst regular-season record first. Until the title is decided, the posts list those teams without pick numbers.

The playoff rules for the writer are in [prompts/_playoffs.md](prompts/_playoffs.md), added to the recap and preview prompts whenever there is a bracket.

## The Toilet Bowl (loser's bracket)

Set `losers_bracket: true` on a football league and the bot runs a last-place bracket for the teams that missed the playoffs, for platforms that can't do one themselves. The posts call it the Toilet Bowl.

- **Shape:** the same as the winners bracket, mirrored. The teams are seeded worst first from the final regular-season standings (L1 finished last), the worst seeds get the round-one byes, and the bracket is fixed with no reseeding. With 6 teams: L3 vs L6 and L4 vs L5 in round 1; L1 and L2 play those games' losers in round 2; the two round-2 losers meet in the final.
- **The loser advances.** The winner of each game is safe, and the loser of the final finishes last. On an exact tie the worse seed advances.
- **Scores:** each team's weekly total, from its starting lineup. The platform's own consolation pairings are ignored.
- **Where it shows:** the recap and preview from the last regular-season week's recap on, as `{{LOSERS_TABLE}}` (added at the end if the writer leaves it out). The bracket is rebuilt from the standings and scores on every run, so a missed or rerun post can't leave it out of step.
- Put the stakes for last place in the league's `context`, so the writer can use them.

## Game-day posts (playoffs)

In the playoffs, add `gameday` to a football league's `reports` and the bot posts a check-in at 10am Eastern (or an hour before the first kickoff, if that's earlier) on every game day after the week's first. The preview covers the first. In a typical week that means Saturday (when there are Saturday games), Sunday and Monday night.

- **Where it stands:** a table with each playoff and Toilet Bowl game: points banked, starters left to play and the chance to win. A game the trailing team can no longer change is marked won or lost.
- **What moved:** each game's chance before and after the last game day, and the starters who beat or missed their projection by the most.
- **Game to watch:** the NFL game on the day with the most at stake: projected points of starters in close matchups, weighted by how close.
- **Lineup alarms:** starters still to play who are listed out, doubtful or questionable; starters with no game; empty slots.
- **Title odds:** each team's chance to win it all, and with a Toilet Bowl each team's chance of last place.
- **The Monday cliffhanger:** on the week's last game day, what the trailing team needs from its players left.

How it works:
- **The chance to win** uses a normal approximation. Each team's expected final score is its points banked plus its starters' projections; a starter listed out counts zero and a doubtful one a quarter. The spread is scaled so a full lineup varies as much as the league's teams did week to week. The title and last-place odds simulate the rest of the bracket 20,000 times.
- **The post describes the day, not the moment it ran.** Points count only for games that kicked off before this game day, so a rerun or a late write gives the same facts.
- **Only for leagues in their playoffs.** The regular-season length comes from the league's saved posts; a league whose `regular_season_weeks` isn't in a saved post yet gets no game-day post.
- **Platform consolation games are left out.** ESPN and Sleeper play consolation matchups that aren't part of either bracket; the bot builds both brackets itself from the final standings.

Rehearse before the playoffs: `--playoffs-after WEEK` pretends the regular season ended after WEEK, so you can see game-day posts on a current week. It must be combined with `--test`, `--dry-run` or `--out-dir`, and it uses a scratch copy of the history, so nothing is saved:

```
python -m fantasybot --report gameday --league "7G ESPN Fantasy Football" --week 14 --day 2026-12-14 --playoffs-after 13 --test
```

From GitHub: Actions → *Write and post now (manual)* → report `gameday`, week, day and *playoffs_after*. A rehearsal always posts to your test server (`DISCORD_WEBHOOK_TEST`, or your private server if that isn't set).

## Season Wrapped

After the championship week's recap, leagues with `wrapped` in their `reports` get one more post: the season with hindsight. You can also run it any time with `--report wrapped` (it covers the season so far).

- **Champion and final standings.** With `losers_bracket: true`, also who lost the Toilet Bowl and finished last, and their punishment from the league's `context`. With `draft_lottery: true`, the final rookie draft order.
- **Awards:**
  - MVP, best single game, highest and lowest score, blowout and closest game;
  - luckiest and unluckiest team (wins compared with an average schedule);
  - best and worst lineup setter (points left on the bench, games lost to lineup choices);
  - the most one-man team.
- **Trades, graded:** points each side's new players actually scored for them.
- **Waiver wire:** best pickups, worst FAAB buys, drops that came back to haunt, and the busiest and laziest managers.
- **Draft in hindsight:** steals, busts and the best draft class.
- **Rivalries and schedule luck:** each team's nemesis, and its record with every other team's schedule.
- **Team by team:** a card for each manager with a superlative title.

Edit the Wrapped prompt for your league's style (for example `prompts/nfl-redraft/wrapped.md`) to change it.

## Your personal briefing

A private briefing about your own team. It runs **only on your own computer**, never on GitHub: the bot refuses to run it there. It never posts to a league server.

- **Lineup check** for the coming week:
  - empty starting spots;
  - starters who are out, doubtful or on bye;
  - better bench options for each slot (an RB slot only takes an RB), judged on ESPN projections, or this-season value on Sleeper.
- **Waiver targets:** the best unrostered players, your needs first. Each comes with a suggested FAAB bid, sized by how much he'd improve your current starter (a token bid for depth, up to 30% of what you have left for a clear upgrade). Sleeper leagues also show how many other leagues are adding him.
- **Buy-low targets:** players at your need positions whose value fell this month, on teams likely to sell (rebuilding, or low playoff odds).
- **Best trade partners:** teams whose surplus matches your needs, and vice versa.
- **Watchlist:** players you list under `watchlist:` for the league in `config.yaml`, with value, 30-day trend and who has them.

Run it on your Mac:

```bash
.venv/bin/fantasybot --report personal --dry-run              # print it here
.venv/bin/fantasybot --report personal                        # post it to your private channel
```

- **Posting to Discord:** make a private Discord server or channel for yourself, create a webhook in it, and add `DISCORD_WEBHOOK_PERSONAL=…` to your `.env`. Without it, the briefing is skipped with a note (`--dry-run` still prints it).
- **Which leagues:** every league that has `my_team` set and `personal` in its `reports`.
- **Every Thursday automatically (optional):** run `crontab -e` and add this line. It runs at 2pm on Thursdays while your Mac is awake, and a briefing that already went out isn't sent twice.
  ```
  0 14 * * 4 cd ~/Documents/GitHub/FantasySummaryBot && .venv/bin/fantasybot --report personal >> .cache/personal.log 2>&1
  ```
- **In the chat:** everything in the briefing is also available there ("check my lineup", "who should I pick up?").

## Dynasty Outlook (dynasty leagues)

A monthly post ranking every roster on **future value** and **win-now strength**, using [FantasyCalc](https://fantasycalc.com)'s free crowd-sourced dynasty trade values. They come from real trades, matched to your league's superflex and PPR settings. For each team it shows:

- **Future score:** the consensus value of its starting lineup plus 5 depth players, and its future picks. Next year's picks are valued early, mid or late from the original owner's record, and traded picks are tracked.
- **Win-now score:** this-season value of the best possible lineup.
- **Age profile:** value-weighted age, value held by players 24 and younger, and value tied up in players past their position's typical decline age (RB 27+, WR/TE 30+, QB 34+).
- **Positional strengths and needs** compared with the league, and the roster's 30-day value trend.
- **A window label:** 🏆 Juggernaut · 💪 Contender · ⏳ Window closing · 📈 Rising · 🔨 Rebuild · 😐 Stuck in the middle.

The post also covers the league's best young players, the biggest value risers and fallers, pick hoarders, and month-over-month movement. Weekly recaps in dynasty leagues get a line or two about big value movers.

Sleeper dynasty leagues are detected automatically. Force it either way with `dynasty: true/false` on a league in `config.yaml`, and add `dynasty` to its `reports:` list to schedule it. To run it now: `--report dynasty`.

## Basketball streaming plan

For an ESPN basketball league with a weekly acquisition limit (say 4), the bot works out which free agents to add and drop to
score the most points that count this week. It uses no AI and only recommends: you make the moves in the ESPN app.

```bash
.venv/bin/fantasy-stream --league "ESPN Basketball"     # add --json for the raw data
```

(Use the `.venv/bin/` command from the project folder: plain `python -m fantasybot.stream` only works with the virtual environment active.)

The website shows the same plan: pick the basketball league in the dashboard and it opens the **Weekly plan** page (the draft board is linked from there). The chat for that league has it as its `streaming_plan` tool ("who should I stream this week?").

How it decides:
- **Value:** a player's expected points per game are his scoring rate per minute times the minutes he should play. The rate comes from
  ESPN's last-7-day, last-15-day and season points per minute (scored by your league's rules) and ESPN's own projection, so a few hot
  games can't swing it. The minutes are the average of his last five games.
- **Coming back from injury:** ESPN calls a player ACTIVE the moment he returns, so the plan reads his game log instead. If he missed
  2+ of his team's last five games, or played far fewer minutes than usual in one, those games are left out and he's counted for at
  least 85% of his season minutes. He's tagged "coming back from injury?" so you can see why.
- **Games:** the NBA schedule for the rest of the matchup week (Monday to Sunday). Only games that make your daily lineup count, so a
  streamer adds nothing on a day when your starters already all play.
- **Injuries and return dates:** ESPN's fantasy data has no return dates, but its public injuries feed does. For each injured player the plan
  counts only the games on or after his expected return (shown as "expected back Wed Nov 18 (illness)" or "out until Fri Nov 27
  (quadriceps)") and gives him an 85% chance of being back on time, since the estimates slip. Without a date (a few deep-bench players, or if
  the feed can't be reached) it falls back on his status alone: OUT scores nothing, questionable and day-to-day are discounted. When a teammate averaging 24+ minutes is out,
  his minutes go to the players at his positions (shown as "+N min"), up to 38 a game.
- **Head-to-head:** your league is won week by week, so it reads this week's opponent and the score, values their roster the same way,
  and shows your chance to win the week. That chance counts each player's game-to-game swings and also how far a team's expected
  total can be off (about 11%), so it won't claim certainty on day two. The more lopsided the matchup, the less a point this week can
  change who wins: this week's points count for less (35% at a 93% win chance, never under 5%) and the moves lean toward next week,
  which can mean a Sunday add for a player with no game left this week.
- **Injured reserve:** a player who is OUT on an active spot is suggested for an open injured-reserve spot first. It's free (not an
  acquisition) and opens a roster spot.
- **Next week:** next week's points count for `lookahead` (default 50%) next to this week's. A Sunday add with four games next week
  beats one with one, and dropping a good player is charged for the games he'd play next week.
- **Timing:** it can add on day one or swap midweek (Monday–Wednesday team now, Thursday–Sunday team later). Each add is one
  acquisition; it reads how many you have left from ESPN. Moves for today are marked **Today**, the rest **Later**: check those
  again on their day, because injuries and form change.
- **Reserve:** until Thursday it holds back `reserve_moves` (default 1) acquisitions for an injury, unless a move gains 25+ points.
- **Waivers:** players ESPN has on waivers can't be added yet, so they're listed apart, and anyone you drop is on waivers for the
  league's waiver period (24 hours here), so you can't get him back this week.
- **Locks:** adds and drops lock at the day's first game; lineup spots lock game by game. The plan assumes you set your best lineup
  every day.
- **Never dropped:** players in `undroppable`, anyone in the league's top `keep_top` (default 30) by normal output, players ESPN won't
  let you drop, and your injured-reserve players.
- **Roles: core, bubble, stream spot.** Each player on your roster (and each free agent) is compared with replacement level: the
  free agent ranked at your weekly acquisition limit (say the 4th best healthy one, since you can always get that). **Core**
  players clearly beat it (3+ points a game): keep them. **Bubble** players beat it a little. **Stream spots** are the ones a
  streamed spot beats: replacement level in the extra games a streamer is picked for (the busiest 20% of teams' schedules, not the
  average team's). Only as many spots can be streamed as you have acquisitions a week, so the weakest droppable players under that
  bar fill them, lowest first. Free agents who'd be core on your team are listed as worth keeping, not just streaming, with their
  return date if they're hurt.
- **A season-long acquisition cap**, if your league has one, is respected. When it can bind (fewer left than the weekly limit would
  use), every move must also beat what an acquisition is worth in a later week, so a scarce one isn't spent on a two-day +15.
- **The rest of the season (`long_term`, off by default):** set it above 0 and the plan also credits the roster you end the week with
  for each player's points above a streamed spot over the season's remaining weeks (each week 15% less than the last, playoff
  weeks 1.5x). Dropping a core player then costs his rest of season and a breakout add earns his. It's off because it lost
  points in simulation (below); turn it on if the others in your league start picking up the players you drop.

### The streaming strategy, and why

With a weekly acquisition limit, acquisitions don't carry over: one you don't use is gone. Nobody else in the league streams, so
the free-agent pool is deep every week and a player you drop is almost always still there later. That points to:

1. **Use every acquisition, every week,** on the stream spots: the bottom of your roster, the players no better than the wire.
   Pick streamers for the games they have left that make your lineup, not for their name. Swap midweek (a Mon–Wed team, then a
   Thu–Sun team) when it adds games.
2. **Never churn the core.** Your top players beat anything on the wire by a wide margin. `undroppable` and `keep_top` guard
   them, and the plan rarely wants to drop them anyway.
3. **Lean toward next week when this one is decided.** A blowout either way makes this week's points nearly worthless, so the plan
   counts them for less and shifts moves (often a Sunday add) toward next week.
4. **Keep a move in reserve until Thursday** for an injury, unless a move is clearly worth it now.

`scripts/simulate_streaming.py` tests this. It simulates 20-week seasons: 10 teams, 13-man rosters, players whose form drifts,
breakouts, injuries, and nine rivals who never make a move. It then runs the real planner on noisy estimates. Over 10 seasons:

| Strategy | Season points | All-play win rate | Playoff points | Top-10 ppg at the end |
|---|---|---|---|---|
| Never stream | 19,776 | 47% | 3,127 | 291 |
| **The plan (this week + 50% of next)** | **26,461** | **89%** | **4,627** | **313** |
| + rest of season vs a streamed spot, half weight | 26,247 (−215 ± 82) | 88% | 4,619 | 313 |
| + rest of season vs a streamed spot, full weight | 26,047 (−414 ± 115) | 87% | 4,618 | 315 |
| + rest of season vs his own games, full weight | 25,831 (−631 ± 149) | 85% | 4,601 | 309 |

Streaming takes an average team to one that beats almost everyone most weeks, and it ends the season with as strong a core as
holding does. Weighting the rest of the season only cost points. When dropped players stay on the wire, holding a decent
player for later is worth little: you can add him back when his schedule is good. The simulation leaves out rivals who pick up
the players you drop. If yours start doing that, holding matters more, and `long_term` is there for it.

```yaml
- name: ESPN Basketball
  my_team: Cade n em
  undroppable: [Nikola Jokic, Victor Wembanyama]   # names can be partial
  # keep_top: 30
  # lookahead: 0.5       # next week's weight (0 = this week only)
  # reserve_moves: 1     # acquisitions held back until Thursday
  # long_term: 0         # weight of the rest of the season (0 = off; try 0.5 if rivals start grabbing your drops)
```

## Dashboard and chat

A web app on your Mac for everything in this project:

```bash
.venv/bin/fantasy-chat          # after the one-time setup under "Short commands"
```

It opens `http://127.0.0.1:8765` in your browser. Stop it with Ctrl+C.

**Header controls**
- **League picker.**
- **Values:** "Our model" or "Market" (FantasyCalc).
- **Dynasty / This season** (dynasty leagues only).

**Tabs**
- **Rankings:** every player at QB/RB/WR/TE.
  - Columns: both value sources, how far apart they rank him ("Model vs market"), the model's points per game, games left and rest-of-season points, and who rosters him.
  - Filters: position, team or free agents, name search. Sortable, with your players highlighted.
- **My team:**
  - your standing, playoff odds and ranks under both sources;
  - this week's lineup check and waiver targets with FAAB bids;
  - sell-high and buy-low lists (model vs. market), and your best trade partners;
  - your roster with both values.
- **Teams:** standings, playoff odds and each team's strength (and future, in dynasty) under both sources. Click a team to see its roster.
- **Free agents:** the rankings, limited to players on nobody's roster.
- **Trade:**
  - Pick a partner, tick players and picks on each side, and see the verdict under both our model and the market, with rank changes, needs and playoff-odds changes.
  - **Suggest trades** lists value plays, model-based ideas and market-based ideas. One click loads any of them into the analyzer.
  - **Ask Claude about it** hands the trade to the chat.
- **Draft:** plan from your slot (this league's settings or any custom format), or run a mock draft where you click to make your picks.
- **Chat:** talk to Claude about any of it. The chat also works on its own at `/chat`.

- **Ask things like:**
  - "Is Gibbs for Puka and a 2027 1st good for me?"
  - "Find me a QB in the ESPN league."
  - "Check my lineup and who should I pick up?"
  - "Who's likeliest to make the playoffs?"
  - "Run a mock draft: 12 teams, I pick 5th, half PPR."
  - "What did the week 3 recap say?" or "Give me the season Wrapped so far."
- **Trade builder (inside the chat):** click **⇄ Trade builder** to pick your team and a partner and tick players and picks on each side. Value totals update as you go, and **Evaluate in chat** asks Claude for the verdict.
- **Mock drafts:** the simulated managers pick until it's your turn, you say who you take, and it carries on.
- **It uses real data and code.** Claude answers with the same analysis as the posts and the trade and draft tools below. Chats are kept per browser, and follow-up questions remember the conversation.
- **Fast follow-ups:** league data stays loaded for 10 minutes, so only the first question waits on Sleeper or ESPN.
- **Past posts** download automatically from the `history` branch each time the chat starts (into `.cache/history`). Use `--no-sync` to skip this.
- **Cost:** none. It runs on your Claude Code login (`claude` must be installed and logged in) and counts toward your plan's usage.
- **Locked down:**
  - Claude gets read-only league tools and nothing else: no shell, files or web.
  - Claude Code runs without any of your secrets. The chat server fetches league data itself.
  - The page and the tools only answer your own computer, with a fresh random key each launch.
  - The chat has no way to post to Discord.
- **ESPN leagues need your cookies on this Mac.** Create a file named `.env` in the repo folder. Git ignores it, so it never gets committed. Add your cookies as `ESPN_S2=…` and `ESPN_SWID={…}`, the same values as the GitHub secrets.
- **Customize:** change how it talks in `prompts/chat.md`. The trade and draft advice follow `prompts/trade.md` and `prompts/draft_plan.md`.

## Player projection model

Our own model of player value, built only from free, independent [nflverse](https://github.com/nflverse/nflverse-data) data. It uses no ADP, expert rankings or trade values, so it never just echoes the market.

**Using it**
- **As a league's value source:** add `values: model` to a league in `config.yaml`. The trade tool, draft planner, waiver targets, lineup check and Dynasty Outlook then use the model instead of FantasyCalc. For a one-off, use `--values model` on `fantasy-trade` or `fantasy-draft`.
- **Model vs. market:** ask the chat "where does the model disagree with the market?". It lists sell-high candidates on your team and buy-low targets elsewhere, measured in position ranks. Your personal briefing includes this too.
- **During the season:** each player's projection blends in what he has actually scored and how many games he has played, plus his current roster status.
  - **Tuning:** backtested on past seasons. Actual scoring counts as much as the preseason projection after 3 games, and actual availability after 4 weeks.
  - **Result:** the rest-of-season ranking after week 6 improves from 0.52 (preseason only) to 0.64.
- **How it turns into value:**
  - **This season:** expected points above a realistic replacement, meaning the best player still available after teams fill their rosters for your league's lineup and bench. In superflex, stashed quarterbacks make the free QB far worse.
  - **Replacement level** is the best player at the position you could pick up for free, using how many players your league actually rosters there. Your superflex league stashes 42 QBs, so its free-agent QB is very weak, and starting QBs are worth a lot.
  - **WAR (wins above replacement), like baseball's:** points above replacement turned into the extra wins they add, given how much your league's weekly scores swing. In the dashboard, players have rest-of-season and next-season WAR, and teams have lineup WAR.
  - **Uncertainty:** "Expected" counts the range of outcomes. A player near replacement keeps his upside, so he still has value.
  - **Dynasty:** adds the next four seasons, each aged on a production curve by position.
    - **Aging curves:** half fitted from real careers since 2010, half the typical published shapes. QBs peak around 26 and hold into their early 30s, RBs drop sharply after 28, and WRs and TEs peak around 27. The blend predicted future production as well as either curve alone, and fixed an artifact in the fitted QB curve.
    - **Calibration:** each future season is scaled by how much of their projection players like him actually delivered, measured at the same point in the season. Veterans' futures fade faster than projected (lost jobs, injuries). Rookies beat their projections for two years.
    - **Why it matters:** using one discount for everyone undervalued rookies about 1.7× relative to veterans.
    - **Checked out of sample:** factors fitted on early seasons and scored on later ones cut the error in four-season value from about 150 to 124 points and removed a 62-point over-projection. Adding position-specific factors gave no further gain, so they aren't used.
    - **Uncertainty by position:** how far points per game miss the projection is measured per position (QB 3.6, RB 3.9, WR 3.4, TE 2.9), and games played miss by about 4 games whatever the expectation.
  - **Rookie picks:** the average value of this year's rookies around that slot, in the order they'd have been drafted (no hindsight).
  - **Scale:** the league's best player is 10,000.

It predicts each player's season as points per game × games played, using only what's known before week 1:

- **Past scoring and availability:** last season's and a 3-year weighted points per game, plus games played.
- **Week-1 depth chart:** starter or backup. This is the strongest input.
- **Week-1 roster status:** injured reserve, PUP, released or practice squad. It's used only for games played.
- **Profile:** age vs. the position's prime, and draft pick.
- **Situation:** a new team.

Rookies get their own model, with a lighter penalty because it rests on far fewer players: draft pick and depth chart. A player who isn't on the active roster always counts as "not on the depth chart", so old charts and the newer dated snapshots mean the same thing.

The model uses no betting-market data. A version with the team's Vegas total scored the same, so it was dropped.

**How well it works.** The backtest walks forward: each season is predicted using only earlier seasons. Inputs were chosen on 2016–2022, and 2023–2025 is the holdout. Scores are rank correlations (1 = perfect order), and the headline group is **draftable players**: the top 32 QB / 64 RB / 80 WR / 32 TE by last season's points, plus top-64 rookies, chosen from preseason information only. The **fair baseline** repeats last season, but knows the same roster statuses and draft picks the model does.

| 2023–2025 holdout | Model | Plain regression | Fair baseline | Repeat last season |
|---|---|---|---|---|
| Draftable players | **0.641** | 0.592 | 0.504 | 0.415 |
| On the active roster at week 1 | **0.765** | 0.742 | 0.707 | 0.680 |
| All relevant players (includes easy-to-rank cut and IR players) | **0.824** | 0.807 | 0.772 | 0.707 |
| Points-per-game error | **2.62** | 2.72 | 3.02 | 3.11 |

**Plain regression** is a stripped-down version of the model: last season's and 3-year points per game, games played, age, draft pick and roster status, but no depth chart, no elite-production curve and no team change. Much of the gain over the fair baseline is just sensible regression to the mean, so this is the fairer bar. The full model still beats it by 0.06 in both the tuning seasons and the holdout (standard error about 0.01), so the extra inputs do earn their place. The backtest prints the tuning seasons (2016–2022) and the holdout separately, with errors across seasons.

The model beat the fair baseline in every season from 2016 to 2025. An independent audit found no leakage:
- the depth charts and roster statuses are pre-kickoff snapshots;
- feeding in later charts inflates the score, so the test can catch a leak;
- shuffling the depth chart removes its gain.

**Tried and dropped,** because they added nothing on top of the inputs above:
- usage shares and expected fantasy points;
- snap share and injury-report history;
- combine athleticism;
- teammate competition and QB quality;
- schedule strength and coaching changes;
- weighting recent seasons, boosted trees, and predicting season totals directly.

Most of the remaining error is games played: new injuries and lost jobs.

```bash
.venv/bin/python -m fantasybot.model.backtest            # PPR; --rec 0.5 for half PPR
.venv/bin/python -m fantasybot.model.backtest --ablate   # what each input adds
.venv/bin/python -m fantasybot.model.backtest --inseason # tune in-season blending
.venv/bin/python -m fantasybot.model.backtest --calibration # check the dynasty factors on seasons held out of the fit
```

The data downloads once into `.cache/`.

## Short commands

Run this once to get short commands (they work from any folder):

```bash
.venv/bin/pip install -e .
```

| Command | Same as |
|---|---|
| `.venv/bin/fantasy-chat` | `PYTHONPATH=src .venv/bin/python -m fantasybot.chat` |
| `.venv/bin/fantasy-trade …` | `… -m fantasybot.trade …` |
| `.venv/bin/fantasy-draft …` | `… -m fantasybot.draftplan …` |
| `.venv/bin/fantasy-stream …` | `… -m fantasybot.stream …` |
| `.venv/bin/fantasybot …` | `… -m fantasybot …` |
| `.venv/bin/fantasybot setup` | `… -m fantasybot setup` |
| `.venv/bin/fantasybot draft-live …` | `… -m fantasybot draft-live …` |

With the virtual environment active (`source .venv/bin/activate`), drop the `.venv/bin/`.

## Trade tool

Check a trade offer, or find trade ideas, from your terminal (or just ask in the chat). It works in dynasty and redraft leagues, on Sleeper and ESPN. It uses the same values and team analysis as the Dynasty Outlook, then gives an AI verdict (Accept / Decline / Counter) from your team's point of view. Nothing is posted to Discord.

```bash
# Evaluate an offer: you give Gibbs, you get Puka Nacua and a 2027 1st
PYTHONPATH=src .venv/bin/python -m fantasybot.trade --league "7G Dynasty League" \
    --team "dougaccino" --with "Ethical Ball" --give "gibbs" --get "puka, 2027 1st"

# Find fair trades that fill your needs (optionally only with one team)
PYTHONPATH=src .venv/bin/python -m fantasybot.trade --league "7G Dynasty League" --team "dougaccino" --find
```

- **Names are forgiving:** last names, partial names, owner names and picks like `2027 1st` all work.
- **Default team:** set `my_team: <your team name>` on a league in `config.yaml` to skip `--team`.
- **What it shows:**
  - each side's package value and who the trade favors;
  - how each team's future and win-now ranks, age, window and needs change;
  - a counter-offer suggestion that only uses real players and picks.
- **Options:** add `--no-llm` for just the numbers, or `--json` for the raw analysis.
- **Ask Claude Code instead:** you can just ask it, e.g. "evaluate this trade: …", and it will run the tool for you.
- **Playoff odds:** during the regular season, trades also show how each team's playoff odds change. Each lineup's strength is adjusted, then the season is re-simulated.
- **Redraft leagues (like the ESPN league):** trades are judged on this-season values from FantasyCalc's redraft rankings, and only this season's strength and needs count. ESPN has no tradeable future picks.

## Draft strategy

Plan a draft, or get pick-by-pick advice during one:

```bash
# Your league: reads its lineup, team count and rounds. On Sleeper it also reads
# the draft order and every pick made so far, so it works live during the draft.
PYTHONPATH=src .venv/bin/python -m fantasybot.draftplan --league "7G Dynasty League"

# Any draft (a mock, or a league that isn't set up yet)
PYTHONPATH=src .venv/bin/python -m fantasybot.draftplan --teams 12 --slot 5 --rounds 15 --ppr 0.5 \
    --lineup "QB,RB,RB,WR,WR,TE,FLEX,K,DEF"

# During an ESPN draft: say who's gone and who you took
PYTHONPATH=src .venv/bin/python -m fantasybot.draftplan --league espn --slot 5 --taken "gibbs, chase, bijan" --mine "puka"
```

- **How it works:**
  - It simulates the draft 300 times, with other managers taking roughly the best value left, with some randomness and sensible limits like no third tight end.
  - Your simulated picks go to the player who beats his position's replacement level by the most, with a bonus for filling a starting spot.
- **What it shows:**
  - for each of your picks, who is usually still there and what the simulations took;
  - each position's tiers, and the pick where each tier usually runs out;
  - the best players available right now;
  - an AI game plan (`prompts/draft_plan.md`).
- **Formats:** superflex, PPR, snake or linear (`--linear`), third-round reversal, and dynasty startups (`--dynasty`).
- **Rookie drafts:** use `--rookies`, which is automatic for short dynasty drafts on Sleeper. Rookie values only exist once the NFL draft is over.
- **Limits:** kickers and defenses have no consensus values, so the plan tells you to take them with your last picks. Values are a stand-in for ADP, not projections, so the plan doesn't know about news or depth charts.

## Live draft posts

During a snake or linear draft, run this on your own computer:

```bash
.venv/bin/fantasybot draft-live --league "7G Dynasty League"
.venv/bin/fantasybot draft-live --league "7G Dynasty League" --dry-run   # print the posts instead of sending them
```

It checks the league's draft every 30 seconds (`--interval`). After each completed round it posts one short message to that league's own webhook (`DISCORD_WEBHOOK_<LEAGUE_NAME>` in `.env`, never anyone else's) and stops when the last round is posted. Mentions are off, like every post.

- **Each pick** gets a grade from A+ to F, from where the player ranks by trade value (the same values as the [draft strategy](#draft-strategy) tool, from FantasyCalc or `values: model`) against the pick number. A player taken a full round or more after his rank is an A+, and one taken more than half a round before it is an F. A kicker, defense or anyone without a value is left ungraded.
- **The round's steal and reach** are its biggest gaps either way, named only when a pick is at least a seventh of a round off its rank.
- **On the clock:** the post ends with who picks first next round. ESPN doesn't publish the draft order before the draft, so there it appears once round 1 is in.
- **Plain by default:** the post is a template, so it is instant and free. `--ai` has the AI write each round from the same graded facts (`prompts/draft_live.md`); if every writer fails it posts the template, because a round can't be written later.
- **Restarts are safe:** progress is saved per league in `history/<league>/draft-live-<season>.json`. A restart never reposts a round, and a round that was half sent finishes where it stopped. `--dry-run` saves nothing.
- **Limits:** auction drafts aren't supported, and the grades are only as good as the trade values (no news, injuries or team needs).

## History: no repeats, fewer AI calls, running storylines

Every report is saved, including the data, the text, and whether and when it was posted. On GitHub these records live on a separate `history` branch, which the workflow creates on its first run.

- **No double posts:** a report that's already been posted is skipped. Use the **repost** option to send it again.
- **No wasted AI calls:** if the data hasn't changed, the saved text is reused. A dry run followed by a real run uses one AI call, not two. Use **regenerate** to force new text.
- **Continuity:** the AI sees each team's week-by-week record, standing, power rank and playoff odds, earlier awards, and your last 2 posts. It can say "up 3 spots" or "odds crashed from 64% to 31%", follow its own storylines, and avoid repeating jokes.
- **Cached data:** finished weeks never change, so their scores, lineups and transactions are downloaded once and cached.

## Catching up on a season in progress (backfill)

This posts a **draft recap** and then a **recap for every finished week**, in order. Each report uses only what was known at the time, and each one builds on the history of the ones before it. Injuries are left out of past weeks because only current injury statuses are available. Weeks already posted are skipped, so it's safe to run again.

To backfill from GitHub, open Run workflow, check **backfill**, and uncheck **dry_run** when you're ready to post.

To backfill locally and review the posts before sending anything (this uses your own Claude Code login):

```bash
python3 -m venv .venv && .venv/bin/pip install --only-binary=:all: -r requirements.txt
PYTHONPATH=src .venv/bin/python -m fantasybot --league "7G Dynasty League" --backfill --out-dir backfill
# Read backfill/<league>/*.md, then post (the reviewed text is reused, no new AI calls):
export DISCORD_WEBHOOK_URL=...
PYTHONPATH=src .venv/bin/python -m fantasybot --league "7G Dynasty League" --backfill
```

Local runs keep their own `history/` folder, separate from the GitHub `history` branch. To avoid double posts, pick one place to post from: GitHub or local.

Options: `--from-week 3` (skips the draft), `--to-week 5`, `--skip-draft`.

## Customizing

- **Prompts differ by sport and league format.** Each post type has its own prompt for each style of league, because a redraft league can't rebuild, a dynasty league can, and basketball isn't football. The bot looks in `prompts/<sport>-<dynasty|redraft>/<report>.md` first, then `prompts/<sport>/<report>.md`, then `prompts/<report>.md`:
  - `prompts/nfl-dynasty/`: recap, preview, dynasty outlook, draft, wrapped, personal
  - `prompts/nfl-redraft/`: recap, preview, draft, wrapped, personal
  - `prompts/nba-redraft/`: recap, preview, draft, wrapped
  - `prompts/*.md` at the top level are the generic fallback for any other sport, and the chat, trade and draft-planning tools.
  - `prompts/_style.md` holds the personality, plain-words and stay-inside-the-data rules appended to every post.
  - To add a style, add a folder like `prompts/mlb-redraft/` with just the files that differ.
- **Tone and content:** edit the prompt for your league's style, for example [prompts/nfl-redraft/recap.md](prompts/nfl-redraft/recap.md). They're plain-English instructions to the AI.
- **Which AI:** `writer.provider` lists the writers in order. Models are set in `writer.models`, for example `claude: opus` for the strongest writing.
- **New report type:** add `prompts/<name>.md`, then run `--report <name>`. It gets the same facts as `preview`, unless the name is `recap` or `draft`. To schedule it, add a cron line.
- **Per-league prompts:** `prompts: { recap: prompts/recap_spicy.md }` in a league's config.
- **To see exactly what the AI receives:** run with `--dry-run --dump-facts`.

## CLI

```
python -m fantasybot --report recap|preview|gameday|draft|dynasty|wrapped|personal [--league NAME|all] [--week N]
                     [--day YYYY-MM-DD] [--playoffs-after WEEK]
                     [--dry-run] [--no-llm] [--dump-facts] [--out-dir DIR] [--force]
                     [--repost] [--regenerate] [--history-dir DIR]
                     [--backfill [--from-week N] [--to-week N] [--skip-draft]]
python -m fantasybot draft-live --league NAME [--dry-run] [--ai] [--interval SECONDS] [--once]
python -m fantasybot setup [--platform P] [--sport S] [--league-id ID] [--name NAME]
python -m fantasybot.trade --league NAME [--team T] (--with T --give A,B --get C | --find) [--no-llm] [--json]
python -m fantasybot.draftplan [--league NAME] [--slot N --teams N --rounds N --lineup ...] [--taken ...] [--mine ...]
python -m fantasybot.chat [--port 8765] [--no-browser] [--no-sync]
```

## Notes and limits

- ESPN has no official API. This uses the community [`espn-api`](https://github.com/cwendt94/espn-api) package, which can break when ESPN changes things.
- Projections come from ESPN only. Sleeper previews use scoring averages and power rankings instead.
- Playoff odds come from a 10,000-run simulation based on each team's scoring so far, pulled toward the league average early in the season. Divisions aren't modeled.
- Category (H2H-cats) leagues get standings, results and win-rate-based odds, but no player-level awards.
- The bot posts as a webhook with its own name and avatar. Making it post as your personal Discord account would require a "self-bot", which breaks Discord's Terms of Service and can get your account banned.

## Security & limits

**Secrets**
- Secrets live only in GitHub encrypted secrets or your local environment. `config.yaml` holds no secrets, and `.env`, `.cache/`, `history/` and `backfill/` are gitignored on the main branch.
- A Discord webhook URL works as a password: anyone who has it can post to your channel. The bot never puts it in errors or logs, and it scrubs every configured secret from any error it prints. If a webhook ever leaks, delete it in Discord and create a new one.
- `ESPN_S2` and `CLAUDE_CODE_OAUTH_TOKEN` give access to your ESPN and Claude accounts. Keep them only in GitHub secrets. Logging out of ESPN invalidates the cookie, and `claude setup-token` can issue a new token.
- The bot only sends data to URLs that are real `discord.com` webhooks, so a typo can't send league data anywhere else.

**The workflow**
- **Token:** it has write access only so the last step can save to the `history` branch. The token is never stored on disk, and only that step receives it.
- **Secrets:** they're visible only to the step that runs the bot, never to the steps that install dependencies.
- **Dependencies:** Python packages are pinned to exact versions and installed as prebuilt wheels only. Claude Code is the latest release on every run, so `sonnet` always means the newest Sonnet; the log shows the version and model used.
- **Manual inputs:** they pass through environment variables, never pasted straight into shell code.

**AI writers**
- **Locked down:** Claude Code runs with every tool and MCP server disabled, from an empty temporary folder, so it can only read the prompt and write text.
- **No secrets for Claude:** Claude Code is started without your webhooks, ESPN cookies or other API keys. It gets only its own login token.
- **League data is treated as data:** team and player names are passed to the AI with instructions not to follow anything written inside them.
- **No pings:** `@everyone`, `@here`, and user and role pings are always disabled.
- **Length cap:** each report is capped at 8 Discord messages.

**Privacy**
- Claude and Gemini both receive team names, owner display names, scores and rosters. Gemini's free tier may use that data to improve Google's products. If that bothers your league, use Claude, or `--no-llm`.

**API usage limits.** Every call goes through one budget ([src/fantasybot/net.py](src/fantasybot/net.py)). It caps calls per run, spaces them out, retries rate-limited calls, and prints a usage summary at the end of each run. Caps can be changed under `limits:` in `config.yaml`.

| Service | Their limit | Bot default |
|---|---|---|
| Sleeper | 1,000 calls/min; players list ≤1×/day | ≤300 calls/run, 0.1s apart; players list cached 20h; finished weeks cached |
| ESPN | Unpublished | ≤150 calls/run, 1s apart; finished weeks cached |
| Claude (Code) | Your plan's usage limits | ≤30 calls/run, 5s apart; one call per new report |
| Gemini free tier | Per-minute and per-day caps | ≤25 calls/run, 10s apart; stops at the daily cap and falls back |
| Discord webhooks | ~5 per 2s, 30/min per channel | ≤60 messages/run, 2.5s apart; follows Discord's rate-limit headers |
| FantasyCalc | Unpublished (free public API) | ≤10 calls/run; one call per league format per day, cached |
| GitHub Actions (private) | 2,000 free min/month | ~1–2 min per run, ~8 runs/month |

## Development

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```
