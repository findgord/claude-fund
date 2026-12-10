"""research/fetch_bybit.py: minimal Bybit mainnet public-data fetch for the Step 2 sanity run.

    uv run python -m research.fetch_bybit BTC/USDT:USDT --timeframe 1d

Public endpoints only; no keys. Writes data/bybit/<ID>_<tf>.parquet (OHLCV indexed by bar
open time, UTC), <ID>_funding.parquet (rate indexed by settlement time) and
<ID>_market.json (the ccxt market, incl. taker fee). Step 3 replaces this with the full
checked pipeline (survivorship, migrations, outages).
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import ccxt
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent


def fetch_ohlcv(ex, symbol: str, timeframe: str, since: int) -> pd.DataFrame:
    step = ex.parse_timeframe(timeframe) * 1000
    rows, t = [], since
    while True:
        batch = ex.fetch_ohlcv(symbol, timeframe, since=t, limit=1000)
        if not batch:
            break
        rows += batch
        if batch[-1][0] + step <= t:
            break
        t = batch[-1][0] + step
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df = df.drop_duplicates("ts").sort_values("ts")
    df = df[df["ts"] + step <= ex.milliseconds()]          # drop the bar still forming
    df.index = pd.to_datetime(df.pop("ts"), unit="ms", utc=True)
    return df.astype(float)


def fetch_funding(ex, symbol: str, since: int) -> pd.Series:
    rows, t, window = [], since, 200 * 8 * 3600 * 1000      # 200 events per call at most
    while t < ex.milliseconds():
        batch = ex.fetch_funding_rate_history(symbol, since=t, limit=200,
                                              params={"until": t + window})
        rows += [(b["timestamp"], b["fundingRate"]) for b in batch]
        t += window
    s = pd.DataFrame(rows, columns=["ts", "rate"]).drop_duplicates("ts").sort_values("ts")
    return pd.Series(s["rate"].astype(float).to_numpy(),
                     index=pd.to_datetime(s["ts"], unit="ms", utc=True), name="rate")


def basic_checks(bars: pd.DataFrame, timeframe_s: int) -> list[str]:
    issues = []
    if not bars.index.is_monotonic_increasing or bars.index.has_duplicates:
        issues.append("timestamps not strictly increasing")
    gaps = bars.index.to_series().diff().dt.total_seconds().dropna()
    if (gaps > timeframe_s).any():
        issues.append(f"{int((gaps > timeframe_s).sum())} gaps longer than one bar")
    if (bars["volume"] < 0).any():
        issues.append("negative volume")
    return issues


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("symbol")
    ap.add_argument("--timeframe", default="1d")
    ap.add_argument("--out-dir", type=Path, default=ROOT / "data" / "bybit")
    a = ap.parse_args(argv)

    ex = ccxt.bybit({"enableRateLimit": True})
    market = ex.load_markets()[a.symbol]
    since = int(market["info"]["launchTime"])
    bars = fetch_ohlcv(ex, a.symbol, a.timeframe, since)
    funding = fetch_funding(ex, a.symbol, since)

    a.out_dir.mkdir(parents=True, exist_ok=True)
    sym_id = market["id"]
    paths = [a.out_dir / f"{sym_id}_{a.timeframe}.parquet",
             a.out_dir / f"{sym_id}_funding.parquet", a.out_dir / f"{sym_id}_market.json"]
    bars.to_parquet(paths[0])
    funding.to_frame().to_parquet(paths[1])
    paths[2].write_text(json.dumps(market, indent=2, default=str) + "\n")

    print(f"{sym_id}: {len(bars)} bars {bars.index[0]} -> {bars.index[-1]}; "
          f"{len(funding)} funding events {funding.index[0]} -> {funding.index[-1]}; "
          f"taker {market['taker']}")
    for issue in basic_checks(bars, ex.parse_timeframe(a.timeframe)):
        print("CHECK:", issue)
    for p in paths:
        print(hashlib.sha256(p.read_bytes()).hexdigest(), p.relative_to(ROOT))


if __name__ == "__main__":
    main()
