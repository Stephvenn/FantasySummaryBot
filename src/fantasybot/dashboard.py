"""Data for the web dashboard (chat/server.py serves it at http://127.0.0.1:8765/).

One Board per league holds both value sources (the market's FantasyCalc values and our model's)
over a single connection to the league, plus the model's projections, so every page can show
the two side by side. The analysis itself is the same code the posts, trade and draft tools use.
"""

from __future__ import annotations

from .analysis.dynasty import CORE_POSITIONS, outlook
from .analysis.names import player_key
from .analysis.trade import find_team, value_plays
from .config import Config
from .draftplan import plan_facts
from .model.project import projections
from .model.value import margin_sd, roster_counts, wins_above_replacement
from .personal import Personal
from .report import build_facts
from .services import make_provider
from .trade import LeagueData, idea_facts, load_league, pick_league, trade_facts
from .values import load_values

SOURCES = ("fantasycalc", "model")


class Board:
    def __init__(self, cfg: Config, league: str | None):
        self.cfg = cfg
        self.lg = pick_league(cfg, league)
        provider = make_provider(self.lg)
        self.data: dict[str, LeagueData] = {s: load_league(cfg, self.lg.name, s, provider) for s in SOURCES}
        self.provider = provider
        any_data = self.data["fantasycalc"]
        self.info, self.dynasty = any_data.info, any_data.dynasty
        n = len(any_data.teams)
        counts = roster_counts(provider.rosters())
        self.books = {s: load_values(self.info, n, provider.cache, dynasty=self.dynasty, source=s, rostered=counts) for s in SOURCES}
        # How much weekly scores swing in this league, which turns points into wins (WAR).
        self.margin_sd = margin_sd([s.score for m in provider.schedule() if m.started for s in m.sides])
        try:
            id_field = "espn" if self.info.platform == "espn" else "sleeper"
            self.proj = {str(p[id_field]): p for p in projections(self.info.ppr, provider.cache) if p.get(id_field)}
        except Exception:  # projections are a nice extra here; values still work without them
            self.proj = {}

    # --- shared pieces -------------------------------------------------------------

    def owners(self) -> dict[str, str]:
        teams = self.data["fantasycalc"].teams
        return {rp.platform_id: teams[tid].name for tid, players in self.provider.rosters().items() if tid in teams for rp in players}

    def _projection(self, pid: str) -> dict:
        p = self.proj.get(pid)
        out = {k: p[k] for k in ("ppg", "games_played", "games_left", "rest_of_season", "status", "team")} if p else {}
        s = self.books["model"].surplus.get(pid)
        if s:
            out["war"] = round(wins_above_replacement(s["rest_of_season"], s["games_left"], self.margin_sd), 2)
            out["war_next"] = round(wins_above_replacement(s["next_season"], s["next_games"], self.margin_sd), 2)
        return out

    def team_war(self) -> dict[str, dict]:
        """Each team's wins above replacement from its best lineup (by WAR), this season and next."""
        lineup = [s for s in self.info.lineup if s not in ("K", "DEF")] or ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX"]
        from .analysis.positions import can_fill

        players: dict[str, list[dict]] = {}
        for p in self.players():
            if p["owner"]:
                players.setdefault(p["owner"], []).append(p)
        out = {}
        for team, roster in players.items():
            totals = {}
            for key in ("war", "war_next"):
                pool, total = sorted(roster, key=lambda p: -(p.get(key) or 0)), 0.0
                for slot in sorted(lineup, key=lambda s: s in ("FLEX", "SUPER_FLEX", "WRRB_FLEX", "REC_FLEX")):
                    pick = next((p for p in pool if can_fill(slot, p["pos"])), None)
                    if pick:
                        pool.remove(pick)
                        total += pick.get(key) or 0
                totals[key] = round(total, 1)
            out[team] = totals
        return out

    # --- pages ---------------------------------------------------------------------

    def summary(self) -> dict:
        return {
            "league": self.lg.name, "platform": self.lg.platform, "your_team": self.lg.my_team, "dynasty": self.dynasty,
            "values_setting": self.lg.values, "teams": [t.name for t in self.data["fantasycalc"].teams.values()],
            "lineup": list(self.info.lineup), "superflex": self.info.superflex, "ppr": self.info.ppr,
        }

    def players(self) -> list[dict]:
        """Every valued player at a core position: both sources' values, projection, and who has him."""
        owners, mine = self.owners(), (self.lg.my_team or "").lower()
        market, model = self.books["fantasycalc"].players, self.books["model"].players
        rows = []
        for pid in set(market) | set(model):
            m, k = model.get(pid), market.get(pid)
            ref = k or m
            if ref.position not in CORE_POSITIONS or not ((k and (k.value or k.redraft)) or (m and (m.value or m.redraft))):
                continue
            owner = owners.get(pid, "")
            rows.append({
                "id": pid, "name": ref.name, "pos": ref.position, "age": round(ref.age, 1) if ref.age else None,
                "owner": owner, "mine": bool(owner) and owner.lower() == mine,
                "market": {"value": k.value, "now": k.redraft, "trend": k.trend_30d} if k else None,
                "model": {"value": m.value, "now": m.redraft} if m else None,
                **self._projection(pid),
            })
        return rows

    def teams(self) -> list[dict]:
        """Each team: record and playoff odds (in season), plus strength by both sources."""
        war = self.team_war()
        rows = {t.name: {"team": t.name, "owner": t.owner, **war.get(t.name, {})} for t in self.data["fantasycalc"].teams.values()}
        for s, data in self.data.items():
            for r in outlook(data.assets, self.info.starter_slots):
                rows[r["team"]][s] = {k: r.get(k) for k in ("win_now_rank", "future_rank", "window", "needs", "strengths",
                                                            "win_now_score", "future_score", "avg_age")}
        try:
            for st in build_facts(self.provider, "recap")["standings"]:
                if st["team"] in rows:
                    rows[st["team"]].update({k: st.get(k) for k in ("rank", "record", "points_for", "playoff_pct", "playoff_status", "power_rank")})
        except Exception:  # off-season or no games yet
            pass
        return sorted(rows.values(), key=lambda r: (r.get("rank") or 99, r["team"]))

    def roster(self, team: str | None) -> dict:
        t = find_team(self.data["fantasycalc"].assets, team or self.lg.my_team or "")
        twin = {player_key(a.label): a for a in self.data["model"].assets[t.team_id].assets}
        out = []
        for a in t.assets:
            m = twin.get(player_key(a.label))
            out.append({"name": a.label, "pos": a.position, "age": round(a.age, 1) if a.age else None, "pick": a.is_pick,
                        "market": {"value": a.value, "now": a.redraft}, "model": {"value": m.value, "now": m.redraft} if m else None})
        return {"team": t.name, "owner": t.owner, "assets": out}

    def me(self, team: str | None = None) -> dict:
        """Your briefing: lineup check, waiver targets, buy-lows, trade partners, model vs market."""
        data = self.data[self.lg.values]
        me = Personal(self.provider, team or self.lg.my_team or "", self.dynasty, loaded=(data.info, data.teams, data.assets), source=self.lg.values)
        out = {"team": me.me.name, "values": self.lg.values}
        for key, fn in (("lineup", me.lineup), ("waivers", me.waivers), ("buy_low", me.buy_low), ("partners", me.scouting),
                        ("model_vs_market", me.market_gaps)):
            try:
                out[key] = fn()
            except Exception as e:  # one section failing shouldn't blank the page
                out[key] = {"error": f"{type(e).__name__}: {e}"}
        return out

    def trade(self, team: str | None, partner: str, give: list[str], get: list[str]) -> dict:
        team = team or self.lg.my_team or ""
        return {s: trade_facts(d, team, partner, give, get) for s, d in self.data.items()}

    def ideas(self, team: str | None, partner: str | None = None) -> dict:
        team = team or self.lg.my_team or ""
        return {
            **{s: idea_facts(d, team, partner)["ideas"] for s, d in self.data.items()},
            "value_plays": value_plays(self.data["fantasycalc"].assets, self.data["model"].assets, team, self.dynasty),
        }

    def draft(self, **kw) -> dict:
        kw = {k: v for k, v in kw.items() if v not in (None, "", [])}
        if kw.pop("use_league", True):
            kw.setdefault("league", self.lg.name)
        return plan_facts(self.cfg, **kw)
