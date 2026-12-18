const DISPATCH = "https://api.github.com/repos/Stephvenn/FantasySummaryBot/actions/workflows/preview.yml/dispatches";

export default {
  async fetch() {
    return new Response("ok");
  },

  async scheduled(event, env) {
    const r = await fetch(DISPATCH, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "fantasysummarybot-worker",
      },
      body: JSON.stringify({ ref: "main" }),
    });
    if (!r.ok) throw new Error(`GitHub refused the dispatch: HTTP ${r.status} ${await r.text()}`);
  },
};
