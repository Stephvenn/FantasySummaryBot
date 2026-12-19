"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const ROOT = path.resolve(__dirname, "..", "..");
const S = require(path.join(ROOT, "docs", "setup", "setup.js"));
const html = fs.readFileSync(path.join(ROOT, "docs", "setup", "index.html"), "utf8");

test("Sleeper links give the league id", () => {
  for (const link of [
    "https://sleeper.com/leagues/1401004659988004864",
    "https://sleeper.com/leagues/1401004659988004864/team",
    "sleeper.com/leagues/1401004659988004864/matchup?week=3",
    "https://sleeper.app/leagues/1401004659988004864/roster",
    "  https://www.sleeper.com/leagues/1401004659988004864/standings  ",
  ]) {
    assert.deepEqual(S.parseLeagueLink(link), { ok: true, platform: "sleeper", sport: null, id: "1401004659988004864" }, link);
  }
});

test("ESPN links give the sport and league id", () => {
  const cases = {
    "https://fantasy.espn.com/football/league?leagueId=792227136": ["nfl", "792227136"],
    "https://fantasy.espn.com/football/team?leagueId=792227136&teamId=3&seasonId=2026": ["nfl", "792227136"],
    "https://fantasy.espn.com/football/league/standings?seasonId=2026&leagueId=792227136": ["nfl", "792227136"],
    "fantasy.espn.com/basketball/league?leagueId=123456": ["nba", "123456"],
    "https://fantasy.espn.com/baseball/league?leagueId=42": ["mlb", "42"],
    "https://fantasy.espn.com/hockey/league?leagueId=42": ["nhl", "42"],
    "https://fantasy.espn.com/womens-basketball/league?leagueId=42": ["wnba", "42"],
  };
  for (const [link, [sport, id]] of Object.entries(cases)) {
    assert.deepEqual(S.parseLeagueLink(link), { ok: true, platform: "espn", sport, id }, link);
  }
});

test("links that are not a league say why", () => {
  const reason = (t) => S.parseLeagueLink(t).reason;
  assert.equal(reason(""), "empty");
  assert.equal(reason("not a link at all"), "not-a-link");
  assert.equal(reason("https://sleeper.com/leagues/"), "no-sleeper-id");
  assert.equal(reason("https://fantasy.espn.com/football/league"), "no-espn-id");
  assert.equal(reason("https://fantasy.espn.com/golf/league?leagueId=5"), "unknown-espn-sport");
  assert.equal(reason("https://yahoo.com/f1/12345"), "unknown-site");
  assert.equal(reason("https://evil.example/sleeper.com/leagues/1401004659988004864"), "unknown-site");
});

test("webhook validation matches the bot's WEBHOOK_RE", () => {
  const py = fs.readFileSync(path.join(ROOT, "src", "fantasybot", "delivery", "discord.py"), "utf8");
  const pattern = py.match(/WEBHOOK_RE = re\.compile\(r"(.+)"\)/)[1];
  assert.equal(S.WEBHOOK_RE.source.replace(/\\\//g, "/"), pattern.replace(/\\\//g, "/"));
  const good = [
    "https://discord.com/api/webhooks/1234567890/abc-DEF_123",
    "https://discordapp.com/api/webhooks/1234567890/abc",
    "https://ptb.discord.com/api/v10/webhooks/1234567890/abc",
    "  https://canary.discord.com/api/webhooks/1/x  ",
  ];
  const bad = [
    "", "http://discord.com/api/webhooks/1/x", "https://discord.com/api/webhooks/abc/x", "https://discord.com/api/webhooks/1/",
    "https://evil.com/discord.com/api/webhooks/1/x", "https://discord.com.evil.com/api/webhooks/1/x", "https://discord.com/api/webhooks/1/x?wait=true",
  ];
  const re = new RegExp(pattern);
  for (const u of good) { assert.ok(S.isWebhook(u), u); assert.ok(re.test(u.trim()), u); }
  for (const u of bad) { assert.ok(!S.isWebhook(u), u); assert.ok(!re.test(u.trim()), u); }
});

test("GitHub usernames are read from names and profile links", () => {
  assert.equal(S.parseGithubUser("octo-cat"), "octo-cat");
  assert.equal(S.parseGithubUser("@octo-cat"), "octo-cat");
  assert.equal(S.parseGithubUser("https://github.com/octo-cat/FantasySummaryBot"), "octo-cat");
  assert.equal(S.parseGithubUser("-bad"), "");
  assert.equal(S.parseGithubUser("has space"), "");
  assert.equal(S.parseGithubUser(""), "");
});

test("deep links point at the person's fork", () => {
  const l = S.githubLinks("octo-cat");
  assert.equal(l.fork, "https://github.com/Stephvenn/FantasySummaryBot/fork");
  assert.equal(l.editConfig, "https://github.com/octo-cat/FantasySummaryBot/edit/main/config.yaml");
  assert.equal(l.newSecret, "https://github.com/octo-cat/FantasySummaryBot/settings/secrets/actions/new");
  assert.equal(l.actions, "https://github.com/octo-cat/FantasySummaryBot/actions");
  assert.equal(l.manual, "https://github.com/octo-cat/FantasySummaryBot/actions/workflows/manual.yml");
});

test("league names the bot reserves are renamed, not rejected", () => {
  for (const bad of ["Test", "url", "Personal", "Personal Stuff", "!!!", ""]) {
    assert.ok(!S.validLeagueName(bad), bad);
    assert.ok(S.validLeagueName(S.safeLeagueName(bad)), bad);
  }
  assert.equal(S.safeLeagueName("  The   Boys  "), "The Boys");
});

test("the config names exactly one league with the chosen writer", () => {
  const text = S.buildConfig({ name: "The Boys", platform: "sleeper", id: "1401004659988004864", sport: "nfl", writer: "gemini" });
  assert.match(text, /provider: \[gemini\]/);
  assert.match(text, /league_id: "1401004659988004864"/);
  assert.match(text, /reports: \[recap, preview, gameday, wrapped\]/);
  assert.equal((text.match(/^ {2}- name:/gm) || []).length, 1);
  assert.doesNotMatch(text, /my_team|context/);
  assert.match(S.buildConfig({ name: "x", platform: "espn", id: "1", sport: "nba", writer: "claude" }), /provider: \[claude\]/);
});

test("inside jokes and team names stay safe in the config", () => {
  const text = S.buildConfig({
    name: 'Dave\'s "Dynasty": #1', platform: "espn", id: "5", sport: "nfl", writer: "gemini",
    myTeam: "Team: #1 \u{1F3C8}", context: "  - last place\twears a jersey\n\n# not a comment\nsay \"hi\": ok\r\n",
  });
  assert.match(text, /my_team: "Team: #1 \u{1F3C8}"/u);
  assert.match(text, /context: \|/);
  assert.match(text, /\n {6}- last place wears a jersey\n\n {6}# not a comment\n {6}say "hi": ok\n$/);
});

test("secrets are listed for the chosen writer and ESPN privacy", () => {
  const names = (s) => S.secretsNeeded(s).map((r) => r.name);
  assert.deepEqual(names({ writer: "gemini", platform: "sleeper" }), ["DISCORD_WEBHOOK_URL", "GEMINI_API_KEY"]);
  assert.deepEqual(names({ writer: "claude", platform: "espn", espnPrivate: false }), ["DISCORD_WEBHOOK_URL", "CLAUDE_CODE_OAUTH_TOKEN"]);
  assert.deepEqual(names({ writer: "gemini", platform: "espn", espnPrivate: true }), ["DISCORD_WEBHOOK_URL", "GEMINI_API_KEY", "ESPN_S2", "ESPN_SWID"]);
  const row = S.secretsNeeded({ writer: "gemini", platform: "sleeper", webhook: " https://discord.com/api/webhooks/1/x ", geminiKey: "AIza" })[0];
  assert.equal(row.value, "https://discord.com/api/webhooks/1/x");
});

test("SWID values are cleaned up", () => {
  const guid = "1A2B3C4D-1234-5678-9ABC-DEF012345678";
  assert.equal(S.normalizeSwid(`{${guid}}`), `{${guid}}`);
  assert.equal(S.normalizeSwid(`%7B${guid}%7D`), `{${guid}}`);
  assert.equal(S.normalizeSwid(` "${guid}" `), `{${guid}}`);
  assert.ok(S.swidLooksRight(`{${guid}}`));
  assert.ok(!S.swidLooksRight("nope"));
});

test("Sleeper details are summarised, and unsupported sports flagged", () => {
  const d = S.describeSleeper({ name: "7G", season: "2026", sport: "nfl", total_rosters: 12, status: "in_season" }, 12);
  assert.deepEqual([d.name, d.season, d.sportWord, d.teams, d.supported], ["7G", "2026", "football", 12, true]);
  assert.equal(S.describeSleeper({ sport: "lcs" }, 0).supported, false);
});

test("every element the page script looks up exists in the page", () => {
  const ids = new Set([...html.matchAll(/\bid="([^"]+)"/g)].map((m) => m[1]));
  const used = [...html.matchAll(/\$\("([^"]+)"\)/g)].map((m) => m[1]);
  for (const id of used) assert.ok(ids.has(id), `missing id ${id}`);
  for (const step of ["github", "league", "discord", "writer", "config", "secrets", "run", "done"]) assert.ok(ids.has("step-" + step), step);
});

test("the page loads nothing from outside", () => {
  assert.doesNotMatch(html, /<script[^>]+src="https?:/i);
  assert.doesNotMatch(html, /<link[^>]+href="https?:/i);
  assert.doesNotMatch(html, /url\(\s*["']?https?:/i);
  assert.match(html, /<script src="setup\.js"><\/script>/);
});
