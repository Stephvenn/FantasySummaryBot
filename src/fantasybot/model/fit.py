"""Ridge regression and the projection model built on it."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .features import AVAILABILITY_FEATURES, ROOKIE_FEATURES, VETERAN_FEATURES, Row, season_games

MIN_GAMES = 4
MIN_ROWS = 5
POSITIONS = ("QB", "RB", "WR", "TE")


@dataclass
class Ridge:
    features: tuple[str, ...]
    alpha: float = 50.0
    coef: list[float] | None = None
    intercept: float = 0.0
    mu: list[float] | None = None
    sd: list[float] | None = None

    def fit(self, xs: list[dict], ys: list[float]) -> "Ridge":
        x = np.array([[r.get(f, 0.0) for f in self.features] for r in xs], float)
        y = np.asarray(ys, float)
        mu, sd = x.mean(axis=0), x.std(axis=0)
        sd[sd == 0] = 1.0
        z = (x - mu) / sd
        a = z.T @ z + self.alpha * np.eye(len(self.features))
        b = z.T @ (y - y.mean())
        coef = np.linalg.solve(a, b) if self.alpha > 0 else np.linalg.lstsq(a, b, rcond=None)[0]
        self.mu, self.sd, self.coef, self.intercept = mu.tolist(), sd.tolist(), coef.tolist(), float(y.mean())
        return self

    def predict(self, x: dict) -> float:
        return self.intercept + sum(c * (x.get(f, 0.0) - m) / s for c, f, m, s in zip(self.coef, self.features, self.mu, self.sd))

    def weights(self) -> dict[str, float]:
        """Effect of a one-standard-deviation change in each feature (for explaining the model)."""
        return dict(sorted(zip(self.features, (round(c, 2) for c in self.coef)), key=lambda kv: -abs(kv[1])))


class Projector:
    """Per position: a veteran and a rookie model for points per game, and one for games played."""

    def __init__(self, alpha: float = 50.0, drop: tuple[str, ...] = (), rookie_alpha: float = 10.0):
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
