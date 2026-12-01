"""Ridge regression in plain Python (a handful of features, a few thousand rows: no numpy needed),
and the projection model built on it: points per game and share of games played, by position,
with a separate rookie model."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import mean, pstdev

from ..analysis.positions import CORE_POSITIONS
from .features import AVAILABILITY_FEATURES, ROOKIE_FEATURES, VETERAN_FEATURES, Row, season_games

MIN_GAMES = 4  # seasons shorter than this say little about per-game scoring
MIN_ROWS = 5  # fewer training rows than this and a model isn't fitted (ridge copes with few rows)
POSITIONS = CORE_POSITIONS


def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[p] = m[p], m[c]
        if abs(m[c][c]) < 1e-12:
            continue
        for r in range(n):
            if r != c:
                f = m[r][c] / m[c][c]
                m[r] = [x - f * y for x, y in zip(m[r], m[c])]
    return [m[i][n] / m[i][i] if abs(m[i][i]) > 1e-12 else 0.0 for i in range(n)]


@dataclass
class Ridge:
    features: tuple[str, ...]
    alpha: float = 50.0
    coef: list[float] | None = None
    intercept: float = 0.0
    mu: list[float] | None = None
    sd: list[float] | None = None

    def fit(self, xs: list[dict], ys: list[float]) -> "Ridge":
        cols = [[x.get(f, 0.0) for x in xs] for f in self.features]
        self.mu = [mean(c) for c in cols]
        self.sd = [pstdev(c) or 1.0 for c in cols]
        z = [[(x.get(f, 0.0) - m) / s for f, m, s in zip(self.features, self.mu, self.sd)] for x in xs]
        y_mu = mean(ys)
        k = len(self.features)
        xtx = [[sum(r[i] * r[j] for r in z) + (self.alpha if i == j else 0.0) for j in range(k)] for i in range(k)]
        xty = [sum(r[i] * (y - y_mu) for r, y in zip(z, ys)) for i in range(k)]
        self.coef, self.intercept = _solve(xtx, xty), y_mu
        return self

    def predict(self, x: dict) -> float:
        return self.intercept + sum(c * (x.get(f, 0.0) - m) / s for c, f, m, s in zip(self.coef, self.features, self.mu, self.sd))

    def weights(self) -> dict[str, float]:
        """Effect of a one-standard-deviation change in each feature (for explaining the model)."""
        return dict(sorted(zip(self.features, (round(c, 2) for c in self.coef)), key=lambda kv: -abs(kv[1])))


class Projector:
    """Per position: a veteran and a rookie model for points per game, and one for games played."""

    def __init__(self, alpha: float = 50.0, drop: tuple[str, ...] = (), rookie_alpha: float = 10.0):
        # Rookie models rest on ~100 players, so the same penalty shrinks them far more than the veteran models (~1,000+).
        # 10 was chosen on the backtest: holdout rank corr 0.634 -> 0.641 versus 50; going lower adds almost nothing.
        self.alpha, self.rookie_alpha, self.drop = alpha, rookie_alpha, set(drop)
        self.models: dict[tuple[str, str, str], Ridge] = {}

    def fit(self, rows: list[Row]) -> "Projector":
        for pos in POSITIONS:
            for kind, feats in (("vet", VETERAN_FEATURES), ("rookie", ROOKIE_FEATURES)):
                alpha = self.rookie_alpha if kind == "rookie" else self.alpha
                group = [r for r in rows if r.pos == pos and r.rookie == (kind == "rookie") and r.games is not None]
                scored = [r for r in group if (r.games or 0) >= MIN_GAMES]
                if len(scored) >= MIN_ROWS:
                    self.models[(pos, kind, "ppg")] = Ridge(self._features(feats), alpha).fit([r.x for r in scored], [r.ppg for r in scored])
                if len(group) >= MIN_ROWS:
                    share = [(r.games or 0) / season_games(r.season) for r in group]
                    self.models[(pos, kind, "games")] = Ridge(self._features(feats + AVAILABILITY_FEATURES), alpha).fit([r.x for r in group], share)
        return self

    def _features(self, feats: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(f for f in feats if f not in self.drop) or ("pick",)

    def project(self, r: Row) -> tuple[float, float]:
        """(points per game, expected games) for a row."""
        kind = "rookie" if r.rookie else "vet"
        ppg_m, games_m = self.models.get((r.pos, kind, "ppg")), self.models.get((r.pos, kind, "games"))
        ppg = max(0.0, ppg_m.predict(r.x)) if ppg_m else 0.0
        share = min(1.0, max(0.0, games_m.predict(r.x))) if games_m else 0.5
        return ppg, share * season_games(r.season)
