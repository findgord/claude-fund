"""Unit tests for research/backtest.py: next-bar fill, cost model, funding, annualisation."""
import numpy as np
import pandas as pd
import pytest

from research.backtest import (backtest, bars_per_year, deflated_sharpe, funding_per_bar,
                               positions, sharpe, taker_fee_bps)


def make_bars(opens, freq="1D"):
    idx = pd.date_range("2024-01-01", periods=len(opens), freq=freq, tz="UTC")
    o = pd.Series(opens, index=idx, dtype=float)
    return pd.DataFrame({"open": o, "high": o, "low": o, "close": o, "volume": 1.0})


def sig(bars, values):
    return pd.Series(values, index=bars.index)


# ---- next-bar fill -------------------------------------------------------------------

def test_position_is_signal_lagged_one_bar():
    b = make_bars([100] * 5)
    assert positions(b, sig(b, [1, 0, -1, 1, 0])).tolist() == [0, 1, 0, -1, 1]


def test_signal_at_close_misses_the_gap_to_next_open():
    # Price gaps from 100 to 110 between open[2] and open[3].
    b = make_bars([100, 100, 100, 110, 110])
    late = backtest(b, sig(b, [0, 0, 1, 1, 1]), fee_bps=0, slip_bps=0)  # decided at close[2]
    early = backtest(b, sig(b, [0, 1, 1, 1, 1]), fee_bps=0, slip_bps=0)  # decided at close[1]
    assert late.sum() == pytest.approx(0.0)
    assert early.sum() == pytest.approx(0.10)


def test_return_is_open_to_next_open():
    b = make_bars([100, 102, 99, 105])
    r = backtest(b, sig(b, [1, 1, 1, 1]), fee_bps=0, slip_bps=0)
    assert r.tolist() == pytest.approx([0.0, 99 / 102 - 1, 105 / 99 - 1])
    assert len(r) == 3   # the last bar has no next open and is dropped


def test_short_earns_minus_the_move():
    b = make_bars([100, 100, 90, 90])
    r = backtest(b, sig(b, [-1, -1, -1, -1]), fee_bps=0, slip_bps=0)
    assert r.iloc[1] == pytest.approx(0.10)


# ---- cost model ------------------------------------------------------------------------

def test_fee_and_slippage_charged_on_turnover():
    b = make_bars([100] * 6)
    # positions 0, 1, 1, -1, -1, 0 -> turnover 0, 1, 0, 2, 0 (last bar dropped)
    r = backtest(b, sig(b, [1, 1, -1, -1, 0, 0]), fee_bps=5.5, slip_bps=4.5)
    assert r.tolist() == pytest.approx([0, -10e-4, 0, -20e-4, 0])


def test_cost_mult_doubles_fee_and_slippage_only():
    b = make_bars([100] * 4)
    fund = pd.Series([0.001], index=[b.index[1] + pd.Timedelta(hours=8)])
    one = backtest(b, sig(b, [1, 1, 1, 1]), 5.5, 4.5, fund, cost_mult=1)
    two = backtest(b, sig(b, [1, 1, 1, 1]), 5.5, 4.5, fund, cost_mult=2)
    assert one.iloc[1] == pytest.approx(-10e-4 - 0.001)
    assert two.iloc[1] == pytest.approx(-20e-4 - 0.001)


def test_no_trades_no_costs():
    b = make_bars([100] * 4)
    assert backtest(b, sig(b, [0, 0, 0, 0]), 5.5, 5).abs().sum() == 0


def test_taker_fee_from_ccxt_market():
    assert taker_fee_bps({"taker": 0.00055}) == pytest.approx(5.5)


# ---- funding ---------------------------------------------------------------------------

def test_funding_binned_to_bar_holding_the_position():
    b = make_bars([100] * 3)
    d0 = b.index[0]
    events = [d0, d0 + pd.Timedelta(hours=8), d0 + pd.Timedelta(hours=16),
              d0 + pd.Timedelta(days=1)]
    f = funding_per_bar(b.index, pd.Series([1.0, 2.0, 3.0, 4.0], index=events))
    # event at open[0] belongs to the bar before the data; open[1] closes bar 0's window
    assert f.tolist() == [2 + 3 + 4, 0, 0]


def test_long_pays_and_short_receives_positive_funding():
    b = make_bars([100] * 4)
    fund = pd.Series([0.0001] * 3, index=b.index[1] + pd.to_timedelta([8, 16, 24], unit="h"))
    long_ = backtest(b, sig(b, [1, 1, 1, 1]), 0, 0, fund)
    short = backtest(b, sig(b, [-1, -1, -1, -1]), 0, 0, fund)
    assert long_.iloc[1] == pytest.approx(-0.0003)
    assert short.iloc[1] == pytest.approx(+0.0003)


def test_flat_position_pays_no_funding():
    b = make_bars([100] * 3)
    fund = pd.Series([0.01], index=[b.index[0] + pd.Timedelta(hours=8)])
    assert backtest(b, sig(b, [0, 0, 0]), 0, 0, fund).sum() == 0


# ---- signal validation -----------------------------------------------------------------

@pytest.mark.parametrize("bad", [[1, 2, 1], [1, np.nan, 1], [0.5, 0, 0]])
def test_rejects_invalid_signal(bad):
    b = make_bars([100] * 3)
    with pytest.raises(ValueError):
        backtest(b, sig(b, bad), 0, 0)


# ---- annualisation and DSR -------------------------------------------------------------

def test_bars_per_year_uses_365_days():
    assert bars_per_year(make_bars([1] * 10).index) == pytest.approx(365)
    assert bars_per_year(make_bars([1] * 10, "1h").index) == pytest.approx(8760)


def test_sharpe_annualised_with_sqrt_365():
    r = pd.Series([0.01, -0.005] * 50)
    assert sharpe(r, 365) == pytest.approx(r.mean() / r.std() * np.sqrt(365))


def test_dsr_single_trial_is_psr_against_zero():
    rng = np.random.default_rng(0)
    r = pd.Series(rng.normal(0.001, 0.02, 2000))
    dsr = deflated_sharpe(r, 1, 0.0)
    assert 0 < dsr < 1
    assert deflated_sharpe(-r, 1, 0.0) == pytest.approx(1 - dsr, abs=0.02)


def test_dsr_falls_as_trials_grow():
    rng = np.random.default_rng(1)
    r = pd.Series(rng.normal(0.002, 0.02, 2000))
    vals = [deflated_sharpe(r, n, 1 / 2000) for n in (1, 10, 100, 1000)]
    assert vals == sorted(vals, reverse=True)
