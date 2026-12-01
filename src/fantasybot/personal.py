"""Your own weekly report (posted only to your personal webhook) and the chat's personal tools:
lineup check, waiver targets, buy-low trade targets, rival scouting and your watchlist."""

from __future__ import annotations

from .analysis.dynasty import outlook
from .analysis.personal import buy_low, lineup_check, scouting, waiver_targets, watchlist
from .analysis.playoffs import playoff_odds
from .analysis.positions import CORE_POSITIONS
from .analysis.trade import find_team
from .config import LeagueConfig
from .dynasty_report import dynasty_assets
from .providers.base import Provider
from .report_common import league_facts
from .season import as_of, resolve_week, finished_weeks
from .model.value import model_vs_market, roster_counts
from .values import load_values

SELLER_WINDOWS = ("🔨 Rebuild", "😐 Stuck in the middle", "📈 Rising")
SELLER_ODDS = 30  # redraft teams with playoff odds at or below this are likely sellers


class Personal:
    """Everything about one league from your team's point of view (loaded once, reused by each tool)."""

    def __init__(self, provider: Provider, team: str, dynasty: bool, loaded: tuple | None = None, source: str = "fantasycalc"):
        """`loaded` = (info, teams, assets) already fetched, to skip fetching them again; `source` = value source."""
        self.provider, self.dynasty, self.source = provider, dynasty, source
        self.info, self.teams, self.assets = loaded or dynasty_assets(provider, dynasty, source)
        self.me = find_team(self.assets, team)
        self.rows = outlook(self.assets, self.info.starter_slots)
        self.my_row = next(r for r in self.rows if r["team"] == self.me.name)

    @property
    def rostered(self) -> dict[str, int]:
        return roster_counts(self.provider.rosters())

    @property
    def needs(self) -> list[str]:
        return self.my_row["needs"]

    def sellers(self) -> set[str]:
        if self.dynasty:
            return {tid for tid, t in self.assets.items() for r in self.rows if r["team"] == t.name and r["window"] in SELLER_WINDOWS}
        schedule = self.provider.schedule()
        through = max(finished_weeks(schedule, self.info.current_week), default=0)
        if not through:
            return set()
        teams = as_of(self.provider.teams(), schedule, min(through, self.info.reg_season_weeks), self.info.median_wins)
        odds = {r["team"]: r["playoff_pct"] for r in playoff_odds(self.info, teams, schedule, through, sims=2000)}
        return {t.id for t in teams if odds.get(t.name, 100) <= SELLER_ODDS}

    def lineup(self, week: int | None = None) -> dict:
        week = week or resolve_week(self.provider, "preview")
        side = next((s for m in self.provider.matchups(week) for s in m.sides if s.team_id == self.me.team_id), None)
        if side is None or not side.lineup:
            return {"week": week, "note": "no lineup for this week yet (bye, or the platform hasn't set it)"}
        # This week matters, so judge players on this-season value even in dynasty leagues.
        book = load_values(self.info, len(self.teams), self.provider.cache, dynasty=False, source=self.source, rostered=self.rostered)
        values = {rp.name: book.player(rp).redraft for rp in self.provider.rosters().get(self.me.team_id, [])}
        return {"week": week, **lineup_check(side, self.info.starter_slots, values)}

    def waivers(self, limit: int = 8) -> list[dict]:
        book = load_values(self.info, len(self.teams), self.provider.cache, dynasty=self.dynasty, source=self.source, rostered=self.rostered)
        rostered = {rp.platform_id for players in self.provider.rosters().values() for rp in players}
        try:  # a nice extra (Sleeper only); never worth failing the report over
            trending = dict(self.provider.trending_adds()) if hasattr(self.provider, "trending_adds") else {}
        except Exception:
            trending = {}
        faab = self.provider.faab_left().get(self.me.team_id) if self.info.faab_budget else None
        return waiver_targets(book, rostered, self.needs, self.starter_values(), faab, trending, limit)

    def starter_values(self) -> dict[str, int]:
        """Value of your weakest starter at each position (the player a pickup would replace)."""
        out = {}
        for pos in CORE_POSITIONS:
            mine = sorted((a.value for a in self.me.assets if a.position == pos), reverse=True)
            n = max(1, self.info.lineup.count(pos))
            out[pos] = mine[n - 1] if len(mine) >= n else 0
        return out

    def buy_low(self) -> list[dict]:
        return buy_low(self.assets, self.me.team_id, self.needs, self.sellers())

    def scouting(self) -> list[dict]:
        names = {self.assets[tid].name for tid in self.sellers()}
        return scouting(self.rows, self.me.name, {tid for tid, t in self.assets.items() if t.name in names})

    def market_gaps(self, min_gap: int = 5, limit: int = 6) -> dict:
        """Where our model and the market (FantasyCalc) disagree most: players you might sell
        (the market rates them higher) and ones to target (the model does). Gaps are in
        position ranks, e.g. the model has him RB8 and the market RB20 is +12."""
        n = len(self.teams)
        model = load_values(self.info, n, self.provider.cache, dynasty=self.dynasty, source="model", rostered=self.rostered)
        market = load_values(self.info, n, self.provider.cache, dynasty=self.dynasty, source="fantasycalc")
        owner = {rp.platform_id: tid for tid, players in self.provider.rosters().items() for rp in players}
        gaps = [g for g in model_vs_market(model, market) if abs(g["gap"]) >= min_gap]
        where = lambda g: self.teams[owner[g["id"]]].name if g["id"] in owner and owner[g["id"]] in self.teams else "free agent"  # noqa: E731
        mine = lambda g: owner.get(g["id"]) == self.me.team_id  # noqa: E731
        fmt = lambda g: {k: v for k, v in {**g, "team": where(g)}.items() if k != "id"}  # noqa: E731
        return {
            "sell_high_on_your_team": [fmt(g) for g in gaps if mine(g) and g["gap"] < 0][:limit],
            "buy_low_elsewhere": [fmt(g) for g in gaps if not mine(g) and g["gap"] > 0][:limit],
            "model_likes_on_your_team": [fmt(g) for g in gaps if mine(g) and g["gap"] > 0][:limit],
        }

    def watchlist(self, names: list[str]) -> list[dict]:
        book = load_values(self.info, len(self.teams), self.provider.cache, dynasty=self.dynasty, source=self.source, rostered=self.rostered)
        owners = {rp.platform_id: self.teams[tid].name for tid, players in self.provider.rosters().items() if tid in self.teams for rp in players}
        return watchlist(book, names, owners)


def personal_facts(provider: Provider, lg: LeagueConfig, dynasty: bool, week: int | None = None) -> dict:
    if not lg.my_team:
        raise LookupError(f"set my_team for {lg.name} in config.yaml to get a personal report")
    me = Personal(provider, lg.my_team, dynasty, source=lg.values)
    facts = {
        "report": "personal",
        "league": league_facts(me.info, week=week or resolve_week(provider, "preview"), league_type="dynasty" if dynasty else "redraft", dynasty=bool(dynasty)),
        "you": me.me.name,
        "your_outlook": {k: me.my_row.get(k) for k in ("win_now_rank", "future_rank", "window", "needs", "strengths") if k in me.my_row},
        "lineup_check": me.lineup(week),
        "waiver_targets": me.waivers(),
        "buy_low_targets": me.buy_low(),
        "best_trade_partners": me.scouting()[:3],
    }
    if lg.watchlist:
        facts["watchlist"] = me.watchlist(lg.watchlist)
    try:  # needs both value sources; never worth failing the briefing over
        facts["model_vs_market"] = me.market_gaps()
    except Exception:
        pass
    return facts
