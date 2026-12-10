"""research/backtest.py: the one shared backtester (paper Listing 5, adapted per BUILD_PLAN §5).

Every strategy runs through this file. No strategy brings its own fills or costs.

Conventions
- bars: DataFrame indexed by bar open time (UTC, strictly increasing), with columns
  open, high, low, close, volume.
- signal: Series on the same index, values in {-1, 0, +1}, decided at the bar's close.
- Fill at the next bar's open: pos[t] = signal[t-1] is held from open[t] to open[t+1].
- Fee and slippage are charged on every position change: turnover * (fee + slip) * cost_mult.
- Funding (perpetuals): a position held at a funding time pays pos * rate (longs pay when
  the rate is positive). Bar t holds pos[t] over (open[t], open[t+1]], so a funding event
  at exactly open[t+1] is charged to bar t. Funding is never multiplied by cost_mult.
- Returns are simple per-bar returns on 1x notional.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import kurtosis, norm, skew

SECONDS_PER_YEAR = 365 * 86_400  # crypto trades every day: never 252
EULER_GAMMA = 0.5772156649


def taker_fee_bps(market: dict) -> float:
    """Taker fee in basis points from a ccxt market dict (e.g. 0.00055 -> 5.5)."""
    return float(market["taker"]) * 1e4


def bars_per_year(index: pd.DatetimeIndex) -> float:
    """365 for daily bars, 8,760 for hourly bars."""
    step = pd.Series(index).diff().median().total_seconds()
    return SECONDS_PER_YEAR / step


def funding_per_bar(index: pd.DatetimeIndex, funding: pd.Series | None) -> pd.Series:
    """Sum of funding rates settled in (open[t], open[t+1]] for each bar t."""
    out = np.zeros(len(index))
    if funding is not None and len(funding) and len(index) > 1:
        step = index[-1] - index[-2]
        edges = index.append(pd.DatetimeIndex([index[-1] + step]))
        slot = edges.searchsorted(funding.index, side="left") - 1
        ok = (slot >= 0) & (slot < len(index))
        np.add.at(out, slot[ok], funding.to_numpy(dtype=float)[ok])
    return pd.Series(out, index=index)


def backtest(bars: pd.DataFrame, signal: pd.Series, fee_bps: float, slip_bps: float = 5.0,
             funding: pd.Series | None = None, cost_mult: float = 1.0) -> pd.Series:
    """Net per-bar returns of `signal` traded at the next bar's open."""
    sig = signal.reindex(bars.index)
    if sig.isna().any() or not sig.isin([-1, 0, 1]).all():
        raise ValueError("signal must be -1, 0 or +1 on every bar")
    pos = sig.astype(float).shift(1).fillna(0.0)               # act at next open
    r = bars["open"].shift(-1) / bars["open"] - 1               # open[t] -> open[t+1]
    turnover = pos.diff().abs().fillna(pos.abs())
    cost = turnover * (fee_bps + slip_bps) * cost_mult / 1e4
    fund = pos * funding_per_bar(bars.index, funding)
    return (pos * r - cost - fund).dropna()


def positions(bars: pd.DataFrame, signal: pd.Series) -> pd.Series:
    """Position held in each bar (the signal lagged one bar)."""
    return signal.reindex(bars.index).astype(float).shift(1).fillna(0.0)


def sharpe(returns: pd.Series, per_year: float) -> float:
    """Annualised Sharpe ratio, eq. (1) with sqrt(bars per year) in place of sqrt(252)."""
    sd = returns.std()
    return float(returns.mean() / sd * np.sqrt(per_year)) if sd > 0 else 0.0


def deflated_sharpe(returns: pd.Series, n_trials: int, sr_var: float) -> float:
    """Deflated Sharpe ratio, eq. (4), on per-bar returns. Gate: >= 0.95.

    With one trial there is no selection, so SR0 = 0 (the probabilistic Sharpe ratio).
    """
    sr = returns.mean() / returns.std()
    if n_trials <= 1:
        sr0 = 0.0
    else:
        g = EULER_GAMMA
        sr0 = np.sqrt(sr_var) * ((1 - g) * norm.ppf(1 - 1 / n_trials)
                                 + g * norm.ppf(1 - 1 / (n_trials * np.e)))
    g3, g4 = skew(returns), kurtosis(returns, fisher=False)
    z = (sr - sr0) * np.sqrt(len(returns) - 1) / np.sqrt(
        1 - g3 * sr + (g4 - 1) / 4 * sr**2)
    return float(norm.cdf(z))
