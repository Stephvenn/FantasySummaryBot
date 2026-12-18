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
  players: { "111": "Owner 11", "222": "Owner 4" },
  teams: { "Owner 11": "Trevor trevor lawrence Lawrence", "Owner 4": "Biggie H" },
  games: [{ sides: [{ team: "San Antonio Spurs", line: "-218", pct: 68.6 }, { team: "Dak4President", line: "+218", pct: 31.4 }] }],
  open_polls: [{ channel_id: "c", message_id: "m", sides: [
    { team: "San Antonio Spurs", line: "-218", pct: 68.6, answer_id: 1 }, { team: "Dak4President", line: "+218", pct: 31.4, answer_id: 2 }] }],
  graded_through: 14,
  leaderboard: {
    players: [{ team: "Trevor trevor lawrence Lawrence", owner: "Owner 11", bankroll: 1441, right: 1, picked: 1 },
              { team: "Biggie H", owner: "Owner 4", bankroll: 900, right: 0, picked: 1 }],
    chalk: { bankroll: 1046, right: 1, picked: 1 },
  },
  pick_history: { "Owner 11": [{ week: 14, points: 541, picked: 2, right: 1, picks: [
    { team: "Patriots 2", line: "+440", result: "won", paid: 541 }, { team: "Biggie H", line: "-440", result: "lost", paid: 0 }] }] },
  tables: { from: "week 15 preview", bracket: "```\nQUARTERFINALS\n```", toilet_bowl: "```\nROUND 1\n```", odds: "```\nTitle odds\n```" },
};

async function call(payload, { sign = true, fetched = [] } = {}) {
  globalThis.fetch = async (url, init = {}) => {
    fetched.push({ url: String(url), init });
    if (String(url).endsWith("board.json")) return Response.json(board);
    if (String(url).includes("/answers/2")) return Response.json({ users: [{ id: "111", username: "renamed_since" }] });
    if (String(url).includes("/answers/")) return Response.json({ users: [] });
    return new Response(null, { status: 204 });
  };
  const body = JSON.stringify(payload);
  const timestamp = "1700000000";
  const signature = Buffer.from(await crypto.subtle.sign("Ed25519", keys.privateKey, new TextEncoder().encode(timestamp + body))).toString("hex");
  const request = new Request("https://w.example/", {
    method: "POST", body,
    headers: { "X-Signature-Ed25519": sign ? signature : "00".repeat(64), "X-Signature-Timestamp": timestamp },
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
