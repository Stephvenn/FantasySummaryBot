# FantasySummaryBot

Automatic weekly fantasy league posts for Discord: recaps, previews, awards, injuries, roster moves, power rankings, playoff odds and storylines. It works with **ESPN** and **Sleeper**, is built for football, and also handles basketball, baseball and hockey leagues. You can catch up on a season already in progress by backfilling a draft recap and a recap for every week played so far.

**Cost: $0.** It runs on GitHub Actions' free minutes, writes with Google Gemini's free tier, and posts through a Discord webhook. No server or bot hosting needed.

```
ESPN / Sleeper ─▶ stats & playoff odds (Python) ─▶ Gemini writes the post ─▶ Discord webhook
```

All numbers are computed in code. The AI only turns them into prose, so it can't make up scores. If Gemini is down, or no key is set, a plain template post goes out instead.

## Setup (about 10 minutes)

1. **Discord webhook:** in Discord, open Channel settings → Integrations → Webhooks → New Webhook, then copy the URL.
2. **Gemini API key (free):** create one at https://aistudio.google.com/apikey.
3. **Find your league ID:**
   - Sleeper: the number in `sleeper.com/leagues/<ID>/...`. Sleeper gives a league a new ID each season.
   - ESPN: `leagueId=<ID>` in the league URL.
4. **ESPN private leagues only:** on fantasy.espn.com, open your browser's dev tools, go to Application → Cookies, and copy the `espn_s2` and `SWID` values.
5. **Add GitHub secrets:** in the repo, go to Settings → Secrets and variables → Actions → New repository secret:
   - `DISCORD_WEBHOOK_URL`
   - `GEMINI_API_KEY`
   - `ESPN_S2` and `ESPN_SWID` (ESPN private leagues only)
6. **Edit [config.yaml](config.yaml):** set `platform`, `league_id` and `sport`, and optionally add `context` (inside jokes, rivalries) and `reminders`.
7. **Test it:** go to Actions → Fantasy updates → Run workflow, leaving **dry_run** checked. The post appears in the run log. Run it again unchecked to post for real.

## Multiple leagues

You can add as many leagues as you like, and mix ESPN and Sleeper. Add one entry per league under `leagues:` in `config.yaml`. Every scheduled run then posts for each league whose `reports:` list includes that report.

- **One channel for everything:** do nothing extra. All leagues post to `DISCORD_WEBHOOK_URL`.
- **A separate channel per league:** create a webhook in each channel, then add a secret named `DISCORD_WEBHOOK_<LEAGUE_NAME>`. The league name is uppercased with dashes turned into underscores, so `work-league` becomes `DISCORD_WEBHOOK_WORK_LEAGUE`. Then uncomment and adjust the matching line in the workflow's `Run` step. GitHub only gives a workflow the secrets it names explicitly, which keeps the others locked away.
- **ESPN leagues under different ESPN accounts:** use `ESPN_S2_<LEAGUE_NAME>` and `ESPN_SWID_<LEAGUE_NAME>` the same way. Leagues without their own cookies use `ESPN_S2`/`ESPN_SWID`.

## Schedule

These run automatically from [.github/workflows/weekly.yml](.github/workflows/weekly.yml), with times in UTC:

| When | Report |
|---|---|
| Tue 14:00 UTC | `recap`: last week's results, awards, moves, power rankings, playoff odds, next week's matchups |
| Thu 22:00 UTC | `preview`: this week's matchups, game of the week, injured starters, reminders |

To change the times, edit the `cron` lines. Leagues that are out of season are skipped automatically.

## Catching up on a season in progress (backfill)

This posts a **draft recap** and then a **recap for every finished week**, in order. Each report uses only what was known at the time: records, standings, power rankings and playoff odds as of that week. Injuries are left out of past weeks because only current injury statuses are available.

To backfill from GitHub, open Run workflow, check **backfill**, and uncheck **dry_run** when you're ready to post.

To backfill locally and review the posts before sending anything:

```bash
python3 -m venv .venv && .venv/bin/pip install --only-binary=:all: -r requirements.txt
export GEMINI_API_KEY=...            # plus ESPN_S2/ESPN_SWID for private ESPN leagues
PYTHONPATH=src .venv/bin/python -m fantasybot --league my-league --backfill --out-dir backfill
# Read backfill/my-league/*.md. Then, to post them:
export DISCORD_WEBHOOK_URL=...
PYTHONPATH=src .venv/bin/python -m fantasybot --league my-league --backfill
```

Options: `--from-week 3` (skips the draft), `--to-week 5`, `--skip-draft`, and `--delay 8` (seconds between posts, which keeps you under Gemini's free-tier rate limit).

Note that re-running the generator produces new wording, so a later post won't match the version you reviewed word for word.

## Customizing

- **Tone and content:** edit [prompts/recap.md](prompts/recap.md), [prompts/preview.md](prompts/preview.md) or [prompts/draft.md](prompts/draft.md). They're plain-English instructions to the AI.
- **New report type:** add `prompts/<name>.md`, then run `--report <name>`. It gets the same facts as `preview`, unless the name is `recap` or `draft`. To schedule it, add a cron line.
- **Per-league prompts:** `prompts: { recap: prompts/recap_spicy.md }` in a league's config.
- **To see exactly what the AI receives:** run with `--dry-run --dump-facts`.

## CLI

```
python -m fantasybot --report recap|preview|draft [--league NAME|all] [--week N]
                     [--dry-run] [--no-llm] [--dump-facts] [--out-dir DIR] [--force]
                     [--backfill [--from-week N] [--to-week N] [--skip-draft] [--delay S]]
```

## Notes and limits

- ESPN has no official API. This uses the community [`espn-api`](https://github.com/cwendt94/espn-api) package, which can break when ESPN changes things.
- Projections come from ESPN only. Sleeper previews use scoring averages and power rankings instead.
- Playoff odds come from a 10,000-run simulation based on each team's scoring so far. Divisions and median-win scoring aren't modeled.
- Category (H2H-cats) leagues get standings, results and win-rate-based odds, but no player-level awards.
- If the default model name stops working, change `writer.model` in `config.yaml` to any current Gemini model listed in AI Studio.
- The bot posts as a webhook with its own name and avatar. Making it post as your personal Discord account would require a "self-bot", which breaks Discord's Terms of Service and can get your account banned.

## Security & rate limits

**Secrets**
- Secrets live only in GitHub encrypted secrets or your local environment. `config.yaml` holds no secrets, and `.env`, `.cache/` and `backfill/` are gitignored.
- A Discord webhook URL works as a password: anyone who has it can post to your channel. The bot never puts it in errors or logs, and it scrubs every configured secret from any error it prints. If a webhook ever leaks, delete it in Discord and create a new one.
- Your ESPN `espn_s2` cookie gives access to your ESPN account. Keep it only in GitHub secrets. Logging out of ESPN in your browser invalidates it, and you can paste in a fresh one any time.
- The bot only sends data to URLs that are real `discord.com` webhooks, so a typo can't send league data anywhere else.

**The workflow**
- Its GitHub token is read-only (`permissions: contents: read`).
- Secrets are visible only to the step that runs the bot, never to the dependency install.
- Dependencies are pinned to exact versions and installed as prebuilt wheels only, so no third-party build code runs.
- Manual inputs pass through environment variables, never pasted straight into shell code.

**Posted content**
- `@everyone`, `@here`, and user and role pings are always disabled, whatever the AI writes or whatever someone names their team.
- Team and player names are passed to the AI as data, with instructions not to follow anything written inside them.
- Each report is capped at 8 Discord messages, so a runaway response can't flood the channel.

**Privacy**
- Gemini's free tier may use what you send it to improve Google's products. That means team names, owner display names, scores and rosters. If that bothers your league, use `--no-llm`, or a paid Gemini key, which Google says it doesn't use for that.

**Rate limits**

| Service | Limit | What the bot does |
|---|---|---|
| Sleeper | 1000 calls/min; players list ≤1×/day | ≤10 calls/sec, retries 429/5xx with backoff, caches the players list for 20h (shared across leagues and runs) |
| ESPN | Unpublished | ~5–10 calls per report; backfill waits `--delay` seconds between reports |
| Gemini free tier | Per-minute and per-day caps | ≥10s between requests, waits out 429s, stops right away when the daily quota is used up, then posts the plain template instead |
| Discord webhooks | ~5 per 2s per webhook, 30/min per channel | ≥2.5s between messages across all leagues, follows Discord's rate-limit headers, retries 429s, fails loudly rather than silently dropping messages |
| GitHub Actions (private repo) | 2,000 free min/month | ~1–2 min per run, ~8 runs/month; a full backfill is a few minutes |

## Development

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```
