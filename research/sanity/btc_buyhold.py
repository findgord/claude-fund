"""Sanity strategy for Step 2: always long BTC/USDT perpetual (replaces the paper's SPY run).

Not a hypothesis. Run it with a non-H id so it never counts toward N.
"""
import pandas as pd

SYMBOL = "BTC/USDT:USDT"
TIMEFRAME = "1d"


def signal(bars: pd.DataFrame) -> pd.Series:
    return pd.Series(1, index=bars.index)
