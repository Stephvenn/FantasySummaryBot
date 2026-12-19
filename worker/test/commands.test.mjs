import assert from "node:assert/strict";
import { test } from "node:test";
import worker from "../src/index.js";

const ESPN_GUILD = "1402669326120779826";
const env = {
  GUILDS: JSON.stringify({ [ESPN_GUILD]: "7g-espn-fantasy-football" }),
  DISCORD_BOT_TOKEN: "bot",
};
const keys = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]);
env.DISCORD_PUBLIC_KEY = Buffer.from(await crypto.subtle.exportKey("raw", keys.publicKey)).toString("hex");

const board = {
  league: "7G ESPN Fantasy Football", week: 15, start: 1000, stake: 100, locks_at: "2026-12-19T22:00:00+00:00",
  players: { "111": "6", "222": "4" },
  teams: { "6": "Trevor trevor lawrence Lawrence", "4": "Biggie H" },
  games: [{ sides: [{ team: "San Antonio Spurs", line: "-218", pct: 68.6 }, { team: "Dak4President", line: "+218", pct: 31.4 }] }],
  open_polls: [{ channel_id: "c", message_id: "m", sides: [
    { team: "San Antonio Spurs", line: "-218", pct: 68.6, answer_id: 1 }, { team: "Dak4President", line: "+218", pct: 31.4, answer_id: 2 }] }],
  graded_through: 14,
  leaderboard: {
    players: [{ team: "Trevor trevor lawrence Lawrence", team_id: "6", bankroll: 1441, right: 1, picked: 1 },
              { team: "Biggie H", team_id: "4", bankroll: 900, right: 0, picked: 1 }],
    chalk: { bankroll: 1046, right: 1, picked: 1 },
  },
  pick_history: { "6": [{ week: 14, points: 541, picked: 2, right: 1, picks: [
    { team: "Patriots 2", line: "+440", result: "won", paid: 541 }, { team: "Biggie H", line: "-440", result: "lost", paid: 0 }] }] },
  platform: "sleeper", league_id: "9001",
  standings: { from: "week 15 preview", table: "```\n # Team          Rec     PF  Pwr Odds\n 1 Biggie H      9-4 1530.2  2▼1 >99%\n```" },
  power: { from: "week 15 preview", table: "```\n # Team        Move   Rec    AP   Avg\n 1 Biggie H      ▲1   9-4 30-10 118.4\n```" },
  luck: { from: "week 14 recap", table: "```\nTeam         Rec Luck         Pst\nBiggie H     9-4 +1.2    |██    3\n```" },
  matchups: { week: 15, table: "```\nBiggie H     9-4 v 8-5  Dak4Presiden…\n  -130 / +110 · spread -4.5 · o/u 238.5\n```", games: [{
    home: { team_id: "4", team: "Biggie H", record: "9-4", projected: 121.5, line: "-130" },
    away: { team_id: "6", team: "Dak4President", record: "8-5", projected: 117, line: "+110" }, spread: "-4.5", over_under: 238.5 }] },
  awards: { week: 14, high_score: { team: "Biggie H", score: 151.2 }, low_score: { team: "Dak4President", score: 70.1 },
    closest_game: { winner: "Biggie H", loser: "Dak4President", margin: 0.4 }, biggest_blowout: { winner: "Biggie H", loser: "Patriots 2", margin: 62.1 },
    player_of_the_week: { player: "Star Back", position: "RB", points: 38.2, team: "Biggie H" },
    manager_of_the_week: { team: "Biggie H", efficiency_pct: 98 }, best_pickup: { team: "Dak4President", player: "Waiver Guy", position: "WR", points: 22.4, faab: 7 } },
  tables: { from: "week 15 preview", bracket: "```\nQUARTERFINALS\n```", toilet_bowl: "```\nROUND 1\n```", odds: "```\nTitle odds\n```" },
};

async function call(payload, { sign = true, fetched = [], timestamp = String(Math.floor(Date.now() / 1000)), sleeper, signature: forged } = {}) {
  globalThis.fetch = async (url, init = {}) => {
    fetched.push({ url: String(url), init });
    if (String(url).endsWith("board.json")) return Response.json(board);
    if (String(url).startsWith("https://api.sleeper.app/")) return sleeper ? sleeper(url) : new Response("[]", { status: 404 });
    if (String(url).includes("/answers/2")) return Response.json({ users: [{ id: "111", username: "renamed_since" }] });
    if (String(url).includes("/answers/")) return Response.json({ users: [] });
    return new Response(null, { status: 204 });
  };
  const body = JSON.stringify(payload);
  const signature = Buffer.from(await crypto.subtle.sign("Ed25519", keys.privateKey, new TextEncoder().encode(timestamp + body))).toString("hex");
  const request = new Request("https://w.example/", {
    method: "POST", body,
    headers: { "X-Signature-Ed25519": forged ?? (sign ? signature : "00".repeat(64)), "X-Signature-Timestamp": timestamp },
  });
  const waits = [];
  const response = await worker.fetch(request, env, { waitUntil: (p) => waits.push(p) });
  await Promise.all(waits);
  const edit = fetched.find((f) => f.url.includes("/messages/@original"));
  return { response, content: edit && JSON.parse(edit.init.body).content, fetched };
}

const command = (name, user = "111", guild = ESPN_GUILD) =>
  ({ type: 2, application_id: "app", token: "tok", guild_id: guild, member: { user: { id: user, username: "whatever" } }, data: { name } });

test("answers Discord's ping and refuses unsigned requests", async () => {
  assert.equal((await (await call({ type: 1 })).response.json()).type, 1);
  assert.equal((await call({ type: 1 }, { sign: false })).response.status, 401);
});

test("odds shows each side's line and what $100 pays", async () => {
  const { response, content } = await call(command("odds"));
  assert.deepEqual(await response.json(), { type: 5, data: { flags: 0 } });
  assert.match(content, /San Antonio Spurs\s+-218\s+pays \$146/);
  assert.match(content, /Dak4President\s+\+218\s+pays \$318/);
  assert.ok(content.split("```")[1].split("\n").every((line) => line.length <= 38));
  assert.match(content, /```\nPicks lock Sat 5:00 PM ET/);
});

test("leaderboard keeps the board's bankroll order and ends with the chalk", async () => {
  const lines = (await call(command("leaderboard"))).content.split("\n");
  assert.match(lines[2], /^ 1 Trevor trevor law… +\$1,441 1\/1$/);
  assert.match(lines[3], /^ 2 Biggie H +\$900 0\/1$/);
  assert.match(lines[4], /The chalk +\$1,046/);
});

test("balance is private and shows the caller's bankroll and open picks", async () => {
  const { response, content } = await call(command("balance"));
  assert.equal((await response.json()).data.flags, 64);
  assert.match(content, /\*\*Trevor trevor lawrence Lawrence\*\*: \$1,441 \(1\/1 right\)/);
  assert.match(content, /- Dak4President \+218: \$100 to win \$218/);
  assert.match((await call(command("balance", "stranger"))).content, /not on this league's pick'em list/);
});

async function hashed(user, key) {
  const k = await crypto.subtle.importKey("raw", new TextEncoder().encode(key), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return Buffer.from(await crypto.subtle.sign("HMAC", k, new TextEncoder().encode(user))).toString("hex").slice(0, 32);
}

test("the hash matches the Python bot's (key test-key, user 111)", async () => {
  assert.equal(await hashed("111", "test-key"), "029fc7499f1e1705bf6a95c6cba3e3cd");
});

test("a hashed board finds the caller by the keyed hash of their id, and the raw id is not a key", async () => {
  const saved = { players: board.players };
  env.PICKEM_ID_KEY = "test-key";
  board.players = { [await hashed("111", "test-key")]: "6" };
  try {
    assert.match((await call(command("balance"))).content, /\*\*Trevor trevor lawrence Lawrence\*\*: \$1,441/);
    assert.match((await call(command("balance", "stranger"))).content, /not on this league's pick'em list/);
    board.players = { "111": "6" };
    assert.match((await call(command("balance", "stranger"))).content, /not on this league's pick'em list/);
    delete board.players;
    assert.match((await call(command("balance"))).content, /not on this league's pick'em list/);
  } finally {
    board.players = saved.players;
    delete env.PICKEM_ID_KEY;
  }
});

test("a board built before the keyed hashes still matches the raw id", async () => {
  env.PICKEM_ID_KEY = "test-key";
  try {
    assert.match((await call(command("balance"))).content, /\*\*Trevor trevor lawrence Lawrence\*\*/);
  } finally {
    delete env.PICKEM_ID_KEY;
  }
});

test("a server not linked to a league gets nothing from any league", async () => {
  const { response, fetched } = await call(command("odds", "111", "999"));
  assert.match((await response.json()).data.content, /isn't linked to a league/);
  assert.equal(fetched.length, 0);
});

test("mypicks walks through each graded week and the open picks", async () => {
  const { response, content } = await call(command("mypicks"));
  assert.equal((await response.json()).data.flags, 64);
  assert.match(content, /Week 14: 1\/2 right, \$341 → \$1,341/);
  assert.match(content, /✅ Patriots 2 \+440 \(\+\$441\)/);
  assert.match(content, /❌ Biggie H -440/);
  assert.match(content, /- Dak4President \+218/);
});

test("bracket prints the saved tables in order", async () => {
  const { content } = await call(command("bracket"));
  assert.ok(content.indexOf("QUARTERFINALS") < content.indexOf("Toilet Bowl") && content.indexOf("ROUND 1") < content.indexOf("Title odds"));
  assert.match(content, /as of the week 15 preview/);
});

test("a callout posts publicly in the league channel and the recap can parse it back", async () => {
  board.channel_id = "league-channel";
  const callout = (target, claim, channel = "league-channel") =>
    ({ ...command("callout"), channel_id: channel, data: { name: "callout", options: [{ name: "target", value: target }, { name: "claim", value: claim }] } });
  const ok = await (await call(callout("biggie h", "I'm  beating\nyou by 30"))).response.json();
  assert.equal(ok.type, 4);
  assert.equal(ok.data.flags, 0);
  assert.match(ok.data.content, /^📣 \*\*Callout\*\* from \*\*Trevor trevor lawrence Lawrence\*\* to \*\*Biggie H\*\*\n> I'm beating you by 30\n/);
  assert.match((await (await call(callout("Biggie H", "x", "general"))).response.json()).data.content, /only count in <#league-channel>/);
  assert.match((await (await call(callout("Nobody", "x"))).response.json()).data.content, /Pick a team/);
  const suggest = await (await call({ ...callout("big", ""), type: 4 })).response.json();
  assert.deepEqual(suggest, { type: 8, data: { choices: [{ name: "Biggie H", value: "Biggie H" }] } });
});

test("refuses a signed request whose timestamp is more than 5 minutes off, either way", async () => {
  const now = Math.floor(Date.now() / 1000);
  assert.equal((await call({ type: 1 }, { timestamp: String(now - 600) })).response.status, 401);
  assert.equal((await call({ type: 1 }, { timestamp: String(now + 600) })).response.status, 401);
  assert.equal((await call({ type: 1 }, { timestamp: "soon" })).response.status, 401);
  assert.equal((await call({ type: 1 }, { timestamp: String(now - 120) })).response.status, 200);
});

test("poll voters are fetched in parallel and the picks keep the poll order", async () => {
  const order = [];
  let inFlight = 0, peak = 0;
  const original = board.open_polls;
  board.open_polls = [{ channel_id: "c", message_id: "m", sides: [1, 2, 3].map((id) => ({ team: `T${id}`, line: "+100", pct: 50, answer_id: id })) }];
  const fetched = [];
  const run = call(command("balance"), { fetched });
  const base = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    if (!String(url).includes("/answers/")) return base(url, init);
    inFlight++; peak = Math.max(peak, inFlight);
    const id = String(url).match(/answers\/(\d)/)[1];
    await new Promise((r) => setTimeout(r, id === "1" ? 30 : 1));
    order.push(id); inFlight--;
    return Response.json({ users: [{ id: "111" }] });
  };
  const { content } = await run;
  board.open_polls = original;
  assert.equal(peak, 3);
  assert.ok(order[0] !== "1", "the slow first poll answer doesn't hold up the others");
  assert.ok(content.indexOf("T1 ") < content.indexOf("T2 ") && content.indexOf("T2 ") < content.indexOf("T3 "));
});

test("a long reply is cut at a line boundary and an open code block is closed", async () => {
  const original = board.standings;
  const rows = Array.from({ length: 200 }, (_, i) => `${String(i).padStart(3)} Team number ${i} in a long league`);
  board.standings = { from: "week 15 preview", table: "```\n" + rows.join("\n") + "\n```" };
  const { content } = await call(command("standings"));
  board.standings = original;
  assert.ok(content.length <= 2000);
  assert.ok(content.endsWith("\n```"));
  assert.equal(content.split("```").length - 1, 2);
  const lines = content.split("\n");
  assert.ok(lines.slice(2, -1).every((line) => /^ *\d+ Team number \d+ in a long league$/.test(line)), "no row is cut in half");
});

test("standings, power and luck print the saved tables with a legend where the columns need one", async () => {
  const standings = (await call(command("standings"))).content;
  assert.match(standings, /^\*\*Standings\*\* \(as of the week 15 preview\)\n```\n # Team/);
  assert.match(standings, /1 Biggie H +9-4 1530.2 +2▼1 >99%/);
  const power = (await call(command("power"))).content;
  assert.match(power, /\*\*Power rankings\*\*[^]*▲1[^]*AP = all-play/);
  const luck = (await call(command("luck"))).content;
  assert.match(luck, /\*\*Luck and schedule\*\* \(as of the week 14 recap\)[^]*\+1\.2[^]*1 = toughest/);
  for (const { content } of [{ content: standings }, { content: power }, { content: luck }]) assert.ok(content.split("```")[1].split("\n").every((l) => l.length <= 38));
});

test("a command with no data yet says so", async () => {
  const saved = { standings: board.standings, awards: board.awards, matchups: board.matchups };
  Object.assign(board, { standings: null, awards: null, matchups: null });
  assert.equal((await call(command("standings"))).content, "No standings yet.");
  assert.match((await call(command("awards"))).content, /No recap yet/);
  assert.equal((await call(command("matchup"))).content, "No matchups yet.");
  Object.assign(board, saved);
});

test("awards lists the recap's winners, including the manager of the week and the best pickup", async () => {
  const { response, content } = await call(command("awards"));
  assert.equal((await response.json()).data.flags, 0);
  assert.equal(content, [
    "**Week 14 awards**",
    "🏆 High score: Biggie H, 151.2",
    "🪦 Low score: Dak4President, 70.1",
    "😬 Closest game: Biggie H over Dak4President by 0.4",
    "💥 Blowout: Biggie H over Patriots 2 by 62.1",
    "⭐ Player of the week: Star Back (RB), 38.2 for Biggie H",
    "🧠 Manager of the week: Biggie H, 98% lineup efficiency",
    "🔄 Best waiver pickup: Dak4President added Waiver Guy (WR), 22.4 for $7 FAAB",
  ].join("\n"));
  const { manager_of_the_week, best_pickup, ...older } = board.awards;
  board.awards = older;
  assert.doesNotMatch((await call(command("awards"))).content, /Manager of the week|pickup/);
  board.awards = { manager_of_the_week, best_pickup, ...older };
});

const matchupCommand = (team) => ({ ...command("matchup"), data: { name: "matchup", options: team ? [{ name: "team", value: team }] : [] } });
const sleeperScores = () => Response.json([{ roster_id: 4, matchup_id: 1, points: 85.25 }, { roster_id: 6, matchup_id: 1, points: 91 }]);

test("matchup on a Sleeper league shows live scores from Sleeper's public API", async () => {
  const fetched = [];
  const { content } = await call(matchupCommand(), { sleeper: sleeperScores, fetched });
  assert.ok(fetched.some((f) => f.url === "https://api.sleeper.app/v1/league/9001/matchups/15"));
  assert.equal(content, "**Week 15 live scores**\n```\nBiggie H    85.3 -  91.0 Dak4Presi…\n```");
  assert.ok(content.split("```")[1].split("\n").every((l) => l.length <= 38));
  const one = (await call(matchupCommand("dak4president"), { sleeper: sleeperScores })).content;
  assert.match(one, /\*\*Week 15: Biggie H vs Dak4President\*\*\nBiggie H \(9-4\)  proj 121.5  -130\nDak4President \(8-5\)  proj 117.0  \+110\nspread -4.5 · o\/u 238.5\n\*\*Live:\*\* Biggie H 85.3 - 91.0 Dak4President/);
});

test("matchup falls back to the saved lines before kickoff and says so", async () => {
  const early = await call(matchupCommand(), { sleeper: () => Response.json([{ roster_id: 4, points: 0 }, { roster_id: 6, points: 0 }]) });
  assert.equal(early.content, `**Week 15 matchups**\n${board.matchups.table}\nNo live scores yet, so these are the saved projections.`);
  const down = await call(matchupCommand("Biggie H"), { sleeper: () => new Response("", { status: 500 }) });
  assert.match(down.content, /proj 121\.5[^]*No live scores yet/);
  assert.match((await call(matchupCommand("Nobody"))).content, /no game this week/);
});

test("matchup on an ESPN league never calls Sleeper and says live scores aren't available", async () => {
  board.platform = "espn";
  const fetched = [];
  const { content } = await call(matchupCommand(), { sleeper: sleeperScores, fetched });
  board.platform = "sleeper";
  assert.ok(!fetched.some((f) => f.url.includes("sleeper.app")));
  assert.match(content, /Week 15 matchups[^]*-130 \/ \+110[^]*Live scores aren't available for ESPN leagues/);
});

test("matchup suggests this league's teams as you type", async () => {
  const typing = { ...matchupCommand(), type: 4, data: { name: "matchup", options: [{ name: "team", value: "dak", focused: true }] } };
  assert.deepEqual(await (await call(typing)).response.json(), { type: 8, data: { choices: [] } });
  board.teams["9"] = "Dak4President";
  assert.deepEqual((await (await call(typing)).response.json()).data.choices, [{ name: "Dak4President", value: "Dak4President" }]);
  delete board.teams["9"];
});


test("a garbled signature header is refused as unsigned, not a crash", async () => {
  for (const signature of ["a", "zz", "abc"]) assert.equal((await call({ type: 1 }, { signature })).response.status, 401);
});

test("odds pays what the recap grades, rounding an exact half to even like Python", async () => {
  const saved = board.games;
  board.games = [{ sides: [{ team: "Even", line: "+213", pct: 32 }, { team: "Odd", line: "-213", pct: 68 }] }];
  try {
    assert.match((await call(command("odds"))).content, /Even\s+\+213\s+pays \$312/);
  } finally {
    board.games = saved;
  }
});

test("the luck legend explains Nxt only when the table has that column", async () => {
  assert.doesNotMatch((await call(command("luck"))).content, /Nxt/);
  const saved = board.luck;
  board.luck = { ...saved, table: saved.table.replace("Pst", "Pst Nxt") };
  try {
    assert.match((await call(command("luck"))).content, /Nxt = schedule ahead/);
  } finally {
    board.luck = saved;
  }
});

test("a team name with backticks can't break out of the code block", async () => {
  const saved = board.games;
  board.games = [{ sides: [{ team: "```Hax", line: "+100", pct: 50 }, { team: "Other", line: "-100", pct: 50 }] }];
  try {
    const content = (await call(command("odds"))).content;
    assert.equal(content.split("```").length, 3);
  } finally {
    board.games = saved;
  }
});
