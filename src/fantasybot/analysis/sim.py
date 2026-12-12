"""Helpers shared by the Monte Carlo simulations."""

from __future__ import annotations

import numpy as np


def incidence(idx: list[int], count: int) -> np.ndarray:
    """One row per game, a 1 in the column of the team at `idx`: (draws per game) @ this = totals per team."""
    out = np.zeros((len(idx), count))
    out[np.arange(len(idx)), idx] = 1.0
    return out
