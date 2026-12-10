"""Unit tests for research/gates.py: look-ahead detection, round trips, trial count, end to end."""
import json

import numpy as np
import pandas as pd
import pytest

from research import gates


def make_bars(n=400, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2022-01-01", periods=n, freq="1D", tz="UTC")
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.02, n))), index=idx)
    return pd.DataFrame({"open": close.shift(1).fillna(100), "high": close, "low": close,
                         "close": close, "volume": 1.0})


def causal(bars):    # 10-bar momentum, uses only data up to each close
    return np.sign(bars["close"].pct_change(10)).fillna(0).astype(int)


def peeking(bars):   # trades on tomorrow's close
    return np.sign(bars["close"].shift(-1) - bars["close"]).fillna(0).astype(int)


def rolling_zscore_full_sample(bars):  # normalises with the full-sample mean: subtle look-ahead
    c = bars["close"]
    return np.sign(c - c.mean()).astype(int)


def test_shift_test_passes_causal_strategy():
    ok, _ = gates.shift_test(causal, make_bars())
    assert ok


@pytest.mark.parametrize("fn", [peeking, rolling_zscore_full_sample])
def test_shift_test_catches_look_ahead(fn):
    ok, detail = gates.shift_test(fn, make_bars())
    assert not ok and "removed" in detail


def test_round_trips_count_closes_and_flips():
    pos = pd.Series([0, 1, 1, 0, -1, 1, 1, 0, 0], dtype=float)
    assert gates.round_trips(pos) == 3   # long closed, short flipped to long, long closed


def test_trial_count_ignores_non_hypothesis_ids(tmp_path):
    for i, sr in [("H-0001", 0.01), ("H-0002", -0.02)]:
        (tmp_path / f"{i}.validator.json").write_text(json.dumps({"id": i, "sr_per_bar": sr}))
    (tmp_path / "H-0002.quant-developer.json").write_text("{}")
    n, srs = gates.trial_record(tmp_path, "H-0003", 0.03)
    assert n == 3 and sorted(srs) == [-0.02, 0.01, 0.03]
    n, _ = gates.trial_record(tmp_path, "H-0001", 0.01)   # re-test: N does not grow
    assert n == 2
    (tmp_path / "H-0003.validator.json").write_text(json.dumps({"id": "H-0003", "sr_per_bar": None}))
    n, srs = gates.trial_record(tmp_path, "H-0004", 0.0)   # invalid-signal trial still counts
    assert n == 4 and len(srs) == 3


def test_source_flags(tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_text("def backtest(b): pass\nx = c.shift( -1)\n")
    good = tmp_path / "good.py"
    good.write_text("x = c.shift(1)\n")
    assert len(gates.source_flags(bad)) == 2
    assert gates.source_flags(good) == []


def write_dataset(d, bars):
    d.mkdir()
    bars.to_parquet(d / "BTCUSDT_1d.parquet")
    fund_idx = pd.date_range(bars.index[0], bars.index[-1], freq="8h")
    pd.DataFrame({"rate": 0.0001}, index=fund_idx).to_parquet(d / "BTCUSDT_funding.parquet")
    (d / "BTCUSDT_market.json").write_text(json.dumps({"taker": 0.00055}))


def test_end_to_end_records_all_seven_gates(tmp_path):
    write_dataset(tmp_path / "data", make_bars(800))
    strat = tmp_path / "H-0001.py"
    strat.write_text("import numpy as np\nSYMBOL='BTC/USDT:USDT'\nTIMEFRAME='1d'\n"
                     "def signal(b):\n    return np.sign(b['close'].shift(-1) - b['close'])"
                     ".fillna(0).astype(int)\n")
    (tmp_path / "journal").mkdir()
    rec = gates.run_gates(strat, tmp_path / "data", tmp_path / "journal")
    assert [g["gate"] for g in rec["gates"]] == [1, 2, 3, 4, 5, 6, 7]
    assert rec["gates"][0]["result"] == "FAIL" and rec["failed_gate"] == "no look-ahead"
    assert rec["verdict"] == "REJECT" and rec["n_trials_to_date"] == 1
    assert all(isinstance(g["value"], (int, float, str)) for g in rec["gates"])
