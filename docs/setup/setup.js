"use strict";
// The setup page's logic, with no page in it, so node can load and test it.
(function (root) {
  const REPO = "FantasySummaryBot";
  const UPSTREAM = "Stephvenn";

  // Same pattern as WEBHOOK_RE in src/fantasybot/delivery/discord.py; tests/setup.test.js keeps the two equal.
  const WEBHOOK_RE = /^https:\/\/(?:(?:ptb|canary)\.)?discord(?:app)?\.com\/api\/(?:v\d+\/)?webhooks\/\d+\/[\w-]+$/;

  // ESPN's address word for each sport, and the name config.yaml uses.
  const ESPN_SPORTS = {
    football: "nfl",
    basketball: "nba",
    baseball: "mlb",
    hockey: "nhl",
    "womens-basketball": "wnba",
  };
  const SLEEPER_SPORTS = ["nfl", "nba"];
  const SPORT_WORDS = { nfl: "football", nba: "basketball", mlb: "baseball", nhl: "hockey", wnba: "women's basketball" };

  function parseLeagueLink(text) {
    let raw = String(text || "").trim();
    if (!raw) return { ok: false, reason: "empty" };
    if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(raw)) raw = "https://" + raw;
    let url;
    try {
      url = new URL(raw);
    } catch (e) {
      return { ok: false, reason: "not-a-link" };
    }
    const host = url.hostname.toLowerCase().replace(/^www\./, "");
    const parts = url.pathname.split("/").filter(Boolean);
    if (host === "sleeper.com" || host === "sleeper.app") {
      const at = parts.indexOf("leagues");
      const id = at >= 0 ? parts[at + 1] : "";
      if (/^\d{8,}$/.test(id || "")) return { ok: true, platform: "sleeper", sport: null, id };
      return { ok: false, reason: "no-sleeper-id" };
    }
    if (host === "fantasy.espn.com") {
      const sportWord = parts[0] || "";
      const id = url.searchParams.get("leagueId") || "";
      if (!/^\d+$/.test(id)) return { ok: false, reason: "no-espn-id" };
      const sport = ESPN_SPORTS[sportWord];
      if (!sport) return { ok: false, reason: "unknown-espn-sport", word: sportWord };
      return { ok: true, platform: "espn", sport, id };
    }
    return { ok: false, reason: "unknown-site" };
  }

  function isWebhook(url) {
    return WEBHOOK_RE.test(String(url || "").trim());
  }

  function parseGithubUser(text) {
    let s = String(text || "").trim().replace(/^@/, "");
    const link = s.match(/^(?:https?:\/\/)?(?:www\.)?github\.com\/([^/?#\s]+)/i);
    if (link) s = link[1];
    return /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$/.test(s) ? s : "";
  }

  function githubLinks(user) {
    const repo = `https://github.com/${user}/${REPO}`;
    return {
      account: "https://github.com/signup",
      fork: `https://github.com/${UPSTREAM}/${REPO}/fork`,
      repo,
      editConfig: `${repo}/edit/main/config.yaml`,
      newSecret: `${repo}/settings/secrets/actions/new`,
      secrets: `${repo}/settings/secrets/actions`,
      actions: `${repo}/actions`,
      manual: `${repo}/actions/workflows/manual.yml`,
      post: `${repo}/actions/workflows/post.yml`,
    };
  }

  // The secret name for a league is its name uppercased with anything else as "_" (config.py env_key); these are reserved.
  function envKey(name) {
    return String(name).toUpperCase().replace(/[^A-Z0-9]/g, "_");
  }

  function validLeagueName(name) {
    const key = envKey(name);
    return key.replace(/_/g, "") !== "" && !["PERSONAL", "TEST", "URL"].includes(key) && !key.startsWith("PERSONAL_");
  }

  function safeLeagueName(name) {
    const base = String(name || "").replace(/\s+/g, " ").trim();
    for (const candidate of [base, base + " League", "The " + base, "My Fantasy League"]) {
      if (candidate.trim() && validLeagueName(candidate)) return candidate;
    }
    return "My Fantasy League";
  }

  function yamlString(s) {
    return JSON.stringify(String(s).replace(/[\u0000-\u001f\u007f\u0085\u2028\u2029]/g, " ").trim());
  }

  function yamlBlock(text, indent) {
    return String(text)
      .replace(/\r\n?/g, "\n")
      .split("\n")
      .map((line) => line.replace(/[\u0000-\u001f\u007f\u0085\u2028\u2029]/g, " ").trim())
      .join("\n")
      .trim()
      .split("\n")
      .map((line) => (line ? indent + line : ""))
      .join("\n");
  }

  const WRITER_MODELS = {
    gemini: ["gemini: gemini-flash-latest  # any Gemini model your free API key can use"],
    claude: ["claude: sonnet               # or opus for the strongest writing (uses more of your plan)"],
  };

  function buildConfig(o) {
    const writer = o.writer === "claude" ? "claude" : "gemini";
    const lines = [
      "# FantasySummaryBot settings, made by the setup page. Secrets (the Discord webhook, API keys, ESPN cookies)",
      "# never go in this file; they live in GitHub as repository secrets.",
      "",
      "writer:",
      `  provider: [${writer}]`,
      "  models:",
      `    ${WRITER_MODELS[writer][0]}`,
      "  temperature: 0.9               # Gemini only",
      "  fallback: skip                 # if the AI is unavailable: skip (post nothing, fail loudly) or template (post the plain list of results)",
      "  prompt_dir: prompts",
      "",
      "discord:",
      "  username: Fantasy Summary        # name shown on the bot's posts",
      "",
      "leagues:",
      `  - name: ${yamlString(safeLeagueName(o.name))}   # also names this league's saved history`,
      `    platform: ${o.platform}          # sleeper | espn`,
      `    league_id: ${yamlString(o.id)}`,
      `    sport: ${o.sport}`,
      "    reports: [recap, preview, gameday, wrapped]",
    ];
    const team = String(o.myTeam || "").trim();
    if (team) lines.push(`    my_team: ${yamlString(team)}`);
    const context = yamlBlock(o.context || "", "      ");
    if (context) {
      lines.push("    context: |                 # inside jokes or rules for the writer (it sees this as commissioner notes)", context);
    }
    return lines.join("\n") + "\n";
  }

  function normalizeSwid(value) {
    let s = String(value || "").trim().replace(/^["']|["']$/g, "").replace(/%7B/gi, "{").replace(/%7D/gi, "}");
    if (/^[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}$/.test(s)) s = `{${s}}`;
    return s;
  }

  function normalizeCookie(value) {
    return String(value || "").trim().replace(/^["']|["']$/g, "");
  }

  function swidLooksRight(value) {
    return /^\{[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\}$/.test(value);
  }

  // One row per GitHub secret this setup needs; `value` is "" until the person has pasted it.
  function secretsNeeded(s) {
    const rows = [{ name: "DISCORD_WEBHOOK_URL", value: String(s.webhook || "").trim(), what: "Your Discord webhook link" }];
    if (s.writer === "claude") {
      rows.push({ name: "CLAUDE_CODE_OAUTH_TOKEN", value: String(s.claudeToken || "").trim(), what: "Your Claude token" });
    } else {
      rows.push({ name: "GEMINI_API_KEY", value: String(s.geminiKey || "").trim(), what: "Your Gemini key" });
    }
    if (s.platform === "espn" && s.espnPrivate) {
      rows.push({ name: "ESPN_S2", value: normalizeCookie(s.espnS2), what: "Your ESPN espn_s2 cookie" });
      rows.push({ name: "ESPN_SWID", value: normalizeSwid(s.swid), what: "Your ESPN SWID cookie" });
    }
    return rows;
  }

  function describeSleeper(league, userCount) {
    const sport = String(league.sport || "nfl").toLowerCase();
    return {
      name: league.name || "",
      season: league.season || "",
      sport,
      sportWord: SPORT_WORDS[sport] || sport,
      teams: league.total_rosters || userCount || 0,
      status: league.status || "",
      supported: SLEEPER_SPORTS.includes(sport),
    };
  }

  const api = {
    REPO, UPSTREAM, WEBHOOK_RE, SPORT_WORDS,
    parseLeagueLink, isWebhook, parseGithubUser, githubLinks,
    envKey, validLeagueName, safeLeagueName, buildConfig,
    normalizeSwid, normalizeCookie, swidLooksRight, secretsNeeded, describeSleeper,
  };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.Setup = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
