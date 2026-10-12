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

1. **Discord webhook:** in Discord, open Channel settings → Integrations → Webhooks → New Webhook, then copy the URL.
2. **An AI writer.** Pick one or both; the bot uses the first one that's set up (see `writer.provider` in `config.yaml`):
   - **Claude (recommended):** with a Claude Pro/Max plan, run `claude setup-token` in a terminal and copy the token it prints. Locally, your normal Claude Code login works with no token.
   - **Gemini (free):** create a key at https://aistudio.google.com/apikey.
3. **Find your league ID:**
   - Sleeper: the number in `sleeper.com/leagues/<ID>/...`. Sleeper gives a league a new ID each season.
   - ESPN: `leagueId=<ID>` in the league URL.
4. **ESPN private leagues only:** on fantasy.espn.com, open your browser's dev tools, go to Application → Cookies, and copy the `espn_s2` and `SWID` values.
5. **Add GitHub secrets:** in the repo, go to Settings → Secrets and variables → Actions → New repository secret:
   - `DISCORD_WEBHOOK_URL`, or one `DISCORD_WEBHOOK_<LEAGUE_NAME>` per league (see below)
   - `CLAUDE_CODE_OAUTH_TOKEN` and/or `GEMINI_API_KEY`
   - `ESPN_S2` and `ESPN_SWID` (ESPN private leagues only)
6. **Edit [config.yaml](config.yaml):** set `platform`, `league_id` and `sport`, and optionally add `context` (inside jokes, rivalries) and `reminders`.
7. **Test it:** go to Actions → Fantasy updates → Run workflow, leaving **dry_run** checked. The post appears in the run log. Run it again unchecked to post for real.

## Multiple leagues

You can add as many leagues as you like, and mix ESPN and Sleeper. Add one entry per league under `leagues:` in `config.yaml`. Every scheduled run then posts for each league whose `reports:` list includes that report.

- **One channel for everything:** do nothing extra. All leagues post to `DISCORD_WEBHOOK_URL`.
- **A separate channel or server per league:** create a webhook in each channel, then add a secret named `DISCORD_WEBHOOK_<LEAGUE_NAME>`. The league name is uppercased, with spaces and dashes turned into underscores, so `7G Dynasty League` becomes `DISCORD_WEBHOOK_7G_DYNASTY_LEAGUE`. Then add a matching line to the workflow's `Run` step. GitHub only gives a workflow the secrets it names explicitly.
- **ESPN leagues under different ESPN accounts:** use `ESPN_S2_<LEAGUE_NAME>` and `ESPN_SWID_<LEAGUE_NAME>` the same way.

## Schedule

These run automatically from [.github/workflows/weekly.yml](.github/workflows/weekly.yml), with times in UTC:

| When | Report |
|---|---|
| Tue 14:00 UTC | `recap`: scoreboard, awards, Hall of Shame, storylines, moves, standings & playoff odds, next week |
| Thu 22:00 UTC | `preview`: matchups, game of the week, injured starters, playoff stakes, reminders |

To change the times, edit the `cron` lines. Leagues that are out of season are skipped automatically.

## What goes in a post

- **Tables:** scoreboard, matchups, and standings showing record, points, power rank with ▲▼ movement, and playoff odds. Discord doesn't render markdown tables, so these are monospace code blocks, sized to fit a phone screen.
- **Banter facts** the AI is told to use:
  - lineup blunders, including "lost by 4 while X scored 22 on the bench";
  - what decided each game (one player carrying it, a would-have-won lineup swap, a bust against projection, a heartbreaker under 3 points);
  - roster moves that backfired ("dropped X, who scored 24 for a rival");
  - the biggest upset, bad beat and lucky win.
- **Not included: real-game plays.** Fantasy APIs don't include play-by-play, so the AI is told never to invent specifics like called-back touchdowns.
- **Roster moves land in the week they happened.** Moves are matched to NFL game weeks (Tuesday to Tuesday) by timestamp, so a trade made the Tuesday after week 2 shows up in week 3. Traded draft picks are included.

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

- **Tone and content:** edit [prompts/recap.md](prompts/recap.md), [prompts/preview.md](prompts/preview.md) or [prompts/draft.md](prompts/draft.md). They're plain-English instructions to the AI.
- **Which AI:** `writer.provider` lists the writers in order. Models are set in `writer.models`, for example `claude: opus` for the strongest writing.
- **New report type:** add `prompts/<name>.md`, then run `--report <name>`. It gets the same facts as `preview`, unless the name is `recap` or `draft`. To schedule it, add a cron line.
- **Per-league prompts:** `prompts: { recap: prompts/recap_spicy.md }` in a league's config.
- **To see exactly what the AI receives:** run with `--dry-run --dump-facts`.

## CLI

```
python -m fantasybot --report recap|preview|draft [--league NAME|all] [--week N]
                     [--dry-run] [--no-llm] [--dump-facts] [--out-dir DIR] [--force]
                     [--repost] [--regenerate] [--history-dir DIR]
                     [--backfill [--from-week N] [--to-week N] [--skip-draft]]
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
- **Dependencies:** Python packages are pinned to exact versions and installed as prebuilt wheels only. Claude Code is pinned to an exact version.
- **Manual inputs:** they pass through environment variables, never pasted straight into shell code.

**AI writers**
- **Locked down:** Claude Code runs with every tool and MCP server disabled, from an empty temporary folder, so it can only read the prompt and write text.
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
| GitHub Actions (private) | 2,000 free min/month | ~1–2 min per run, ~8 runs/month |

## Development

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```
