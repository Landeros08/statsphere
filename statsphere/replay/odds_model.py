import math

import numpy as np

MAX_GOALS = 10
MATCH_MINUTES = 93.0
MARGIN = 1.05
MIN_ODDS = 1.01
MAX_ODDS = 100.0
GRID = np.round(np.arange(0.20, 4.01, 0.02), 2)

_K = np.arange(MAX_GOALS + 1)
_LOG_FACT = np.array([math.lgamma(k + 1) for k in _K])
_HOME_MASK = (_K[:, None] > _K[None, :]).astype(float)
_DRAW_MASK = (_K[:, None] == _K[None, :]).astype(float)
_OVER_MASK = ((_K[:, None] + _K[None, :]) >= 3).astype(float)


def _pmf(rates) -> np.ndarray:
    rates = np.atleast_1d(np.asarray(rates, dtype=float))
    safe = np.maximum(rates, 1e-12)
    log_p = _K[None, :] * np.log(safe)[:, None] - rates[:, None] - _LOG_FACT[None, :]
    p = np.exp(log_p)
    p[:, -1] += np.clip(1.0 - p.sum(axis=1), 0.0, None)
    return p


def implied_probabilities(odds: list) -> list:
    inverse = [1.0 / o for o in odds]
    total = sum(inverse)
    return [i / total for i in inverse]


def fit_goal_rates(p_home: float, p_draw: float, p_away: float, p_over: float) -> tuple:
    p = _pmf(GRID)
    home = p @ _HOME_MASK @ p.T
    draw = p @ _DRAW_MASK @ p.T
    over = p @ _OVER_MASK @ p.T
    away = 1.0 - home - draw
    error = (home - p_home) ** 2 + (draw - p_draw) ** 2 + (away - p_away) ** 2 + (over - p_over) ** 2
    i, j = np.unravel_index(np.argmin(error), error.shape)
    return float(GRID[i]), float(GRID[j])


def probabilities(rate_home: float, rate_away: float, minute: float = 0.0, home_goals: int = 0,
                  away_goals: int = 0, home_reds: int = 0, away_reds: int = 0) -> dict:
    remaining = max(0.0, (MATCH_MINUTES - minute) / MATCH_MINUTES)
    lam_home = rate_home * remaining * (0.7 ** home_reds) * (1.15 ** away_reds)
    lam_away = rate_away * remaining * (0.7 ** away_reds) * (1.15 ** home_reds)
    grid = np.outer(_pmf(lam_home)[0], _pmf(lam_away)[0])
    final_home = home_goals + _K[:, None]
    final_away = away_goals + _K[None, :]
    p_home = float(grid[final_home > final_away].sum())
    p_draw = float(grid[final_home == final_away].sum())
    p_over = float(grid[(final_home + final_away) >= 3].sum())
    p_btts = float(grid[(final_home > 0) & (final_away > 0)].sum())
    return {
        "1X2": {"HOME": p_home, "DRAW": p_draw, "AWAY": max(0.0, 1.0 - p_home - p_draw)},
        "OU_2_5": {"OVER": p_over, "UNDER": max(0.0, 1.0 - p_over)},
        "BTTS": {"YES": p_btts, "NO": max(0.0, 1.0 - p_btts)},
    }


def to_odds(probability: float) -> float:
    if probability <= 0:
        return MAX_ODDS
    return round(min(MAX_ODDS, max(MIN_ODDS, 1.0 / (probability * MARGIN))), 2)


def odds_from_probabilities(probs: dict) -> dict:
    return {market: {sel: to_odds(p) for sel, p in sels.items()} for market, sels in probs.items()}
