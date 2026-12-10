"""research/gates.py: computes the seven gates of Table IV for one strategy file.

    uv run python -m research.gates strategies/H-0001.py

A strategy file defines SYMBOL (ccxt symbol, e.g. "BTC/USDT:USDT"), TIMEFRAME (e.g. "1d")
and signal(bars) -> Series of -1/0/+1. Data is read from data/bybit/<ID>_<TIMEFRAME>.parquet,
<ID>_funding.parquet and <ID>_market.json, where <ID> is the Bybit id (e.g. BTCUSDT).

The verdict is written to journal/<id>.validator.json. Ids that are not H-xxxx (sanity
runs) use N = 1 and are never counted as trials.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from research.backtest import (backtest, bars_per_year, deflated_sharpe, positions,
                               sharpe, taker_fee_bps)

ROOT = Path(__file__).resolve().parent.parent
HYP_ID = re.compile(r"^H-\d{4,}$")
COST_MULT = 2.0      # gates 3-7: fee and slippage doubled, funding at actual rate
HOLDOUT = 0.30       # gate 4
WINDOWS = 6          # gate 5
SHIFT_CHECKS = 60    # gate 1: number of cut-off points tested


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_strategy(path: Path):
    spec = importlib.util.spec_from_file_location(f"strategy_{path.stem}".replace("-", "_"), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for name in ("SYMBOL", "TIMEFRAME", "signal"):
        if not hasattr(mod, name):
            raise SystemExit(f"{path}: missing {name}")
    return mod


def data_paths(symbol: str, timeframe: str, data_dir: Path) -> dict[str, Path]:
    sym_id = symbol.split(":")[0].replace("/", "")
    return {"bars": data_dir / f"{sym_id}_{timeframe}.parquet",
            "funding": data_dir / f"{sym_id}_funding.parquet",
            "market": data_dir / f"{sym_id}_market.json"}


def check_signal(sig, index) -> str | None:
    if not isinstance(sig, pd.Series) or not sig.index.equals(index):
        return "signal is not a Series on the bars' index"
    if sig.isna().any() or not sig.isin([-1, 0, 1]).all():
        return "signal has values other than -1, 0, +1"
    return None


def shift_test(signal_fn, bars: pd.DataFrame, checks: int = SHIFT_CHECKS) -> tuple[bool, str]:
    """Gate 1: the signal on data cut off at bar k must equal the full-data signal up to k."""
    full = signal_fn(bars.copy())
    if err := check_signal(full, bars.index):
        return False, err
    start = min(20, len(bars) - 1)
    cutoffs = np.unique(np.linspace(start, len(bars) - 1, checks).astype(int))
    for k in cutoffs:
        cut = bars.iloc[: k + 1].copy()
        part = signal_fn(cut)
        if check_signal(part, cut.index) or not np.array_equal(
                part.to_numpy(), full.iloc[: k + 1].to_numpy()):
            return False, f"signal changes when data after {bars.index[k]} is removed"
    return True, f"{len(cutoffs)} cut-offs identical"


def source_flags(path: Path) -> list[str]:
    """Gate 1 extras: a strategy may not bring its own backtester or read future rows."""
    src = path.read_text()
    flags = []
    if re.search(r"def\s+backtest\b|fee_bps|slip_bps", src):
        flags.append("brings its own backtester or cost model")
    if re.search(r"shift\(\s*-", src):
        flags.append("uses shift(-n), which reads future bars")
    return flags


def round_trips(pos: pd.Series) -> int:
    """Gate 2: a round trip ends whenever an open position is closed or flipped."""
    prev = pos.shift(1).fillna(0.0)
    return int(((prev != 0) & (pos != prev)).sum())


def total_return(r: pd.Series) -> float:
    return float((1 + r).prod() - 1)


def trial_record(journal_dir: Path, this_id: str, this_sr: float | None) -> tuple[int, list[float]]:
    """N = distinct H-ids with a validator verdict, plus this one; and their per-bar SRs.

    Every id counts toward N, even if its signal was invalid (sr_per_bar is null).
    """
    srs = {}
    for f in journal_dir.glob("H-*.validator.json"):
        rec = json.loads(f.read_text())
        if HYP_ID.match(str(rec.get("id", ""))):
            srs[rec["id"]] = rec.get("sr_per_bar")
    srs[this_id] = this_sr
    return len(srs), [float(v) for v in srs.values() if v is not None]


def run_gates(strategy_path: Path, data_dir: Path, journal_dir: Path,
              slip_bps: float = 5.0, gate_id: str | None = None) -> dict:
    mod = load_strategy(strategy_path)
    gate_id = gate_id or strategy_path.stem
    paths = data_paths(mod.SYMBOL, mod.TIMEFRAME, data_dir)
    bars = pd.read_parquet(paths["bars"])
    funding = pd.read_parquet(paths["funding"])["rate"]
    market = json.loads(paths["market"].read_text())
    fee = round(taker_fee_bps(market), 4)
    if funding.index.min() > bars.index[1] or funding.index.max() < bars.index[-2]:
        raise SystemExit("funding history does not cover the bars; re-fetch data")

    per_year = bars_per_year(bars.index)
    sig = mod.signal(bars.copy())
    ok1, detail1 = shift_test(mod.signal, bars)
    flags = source_flags(strategy_path)
    if flags:
        ok1, detail1 = False, "; ".join(flags)

    valid = check_signal(sig, bars.index) is None      # other gates still run if gate 1 fails
    pos = positions(bars, sig) if valid else None
    net2 = backtest(bars, sig, fee, slip_bps, funding, COST_MULT) if pos is not None else None
    gates = []

    def add(num, name, value, rule, passed):
        gates.append({"gate": num, "name": name, "value": value, "rule": rule,
                      "result": "PASS" if passed else "FAIL"})

    add(1, "no look-ahead", detail1, "shift test passes", ok1)
    if net2 is None:
        for num, name, rule in [(2, "sample size", ">= 100"), (3, "costs", "> 0"),
                                (4, "unseen data", "Sharpe >= 0.5"),
                                (5, "walk-forward", ">= 5 of 6"), (6, "significance", "t > 3.0"),
                                (7, "selection bias", "DSR >= 0.95")]:
            add(num, name, "not computed: signal invalid", rule, False)
        sr_bar = None
        n_trials = trial_record(journal_dir, gate_id, None)[0] if HYP_ID.match(gate_id) else 1
    else:
        trips = round_trips(pos)
        add(2, "sample size", trips, "round trips >= 100", trips >= 100)

        tot = total_return(net2)
        add(3, "costs", round(tot, 4), "net return at 2x costs > 0", tot > 0)

        held = net2.iloc[int(len(net2) * (1 - HOLDOUT)):]
        sr_hold = sharpe(held, per_year)
        add(4, "unseen data", round(sr_hold, 3),
            f"Sharpe >= 0.5 on last 30% ({held.index[0].date()} on)", sr_hold >= 0.5)

        wins = [total_return(w) for w in np.array_split(net2, WINDOWS)]
        n_up = sum(w > 0 for w in wins)
        add(5, "walk-forward", f"{n_up} of 6 {[round(w, 3) for w in wins]}",
            "profitable in >= 5 of 6", n_up >= 5)

        sr_full = sharpe(net2, per_year)
        years = len(net2) / per_year
        t = sr_full * np.sqrt(years)
        add(6, "significance", f"t={t:.2f} (SR={sr_full:.2f}, Y={years:.2f})", "t > 3.0", t > 3.0)

        sr_bar = float(net2.mean() / net2.std())
        if HYP_ID.match(gate_id):
            n_trials, srs = trial_record(journal_dir, gate_id, sr_bar)
        else:
            n_trials, srs = 1, [sr_bar]
        # Floor: under no edge, a per-bar SR estimate varies by about 1/T across trials.
        sr_var = max(float(np.var(srs, ddof=1)) if len(srs) > 1 else 0.0, 1 / len(net2))
        dsr = deflated_sharpe(net2, n_trials, sr_var)
        add(7, "selection bias", f"DSR={dsr:.3f} (N={n_trials})", "DSR >= 0.95", dsr >= 0.95)

    failed = next((g["name"] for g in gates if g["result"] == "FAIL"), None)
    inputs = [{"path": str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p),
               "sha256": sha256(p)} for p in (strategy_path, *paths.values())]
    return {
        "id": gate_id, "author": "validator", "strategy": inputs[0]["path"],
        "sanity_run": not bool(HYP_ID.match(gate_id)),
        "inputs": inputs[1:],
        "costs": {"fee_bps": fee, "slip_bps": slip_bps, "cost_mult": COST_MULT,
                  "funding": "actual rate at each settlement"},
        "sample": {"first_bar": str(bars.index[0]), "last_bar": str(bars.index[-1]),
                   "bars": len(bars), "bars_per_year": per_year},
        "gates": gates, "verdict": "REJECT" if failed else "APPROVE", "failed_gate": failed,
        "n_trials_to_date": n_trials, "sr_per_bar": sr_bar,
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("strategy", type=Path)
    ap.add_argument("--id", help="defaults to the strategy file name")
    ap.add_argument("--data-dir", type=Path, default=ROOT / "data" / "bybit")
    ap.add_argument("--journal-dir", type=Path, default=ROOT / "journal")
    ap.add_argument("--slip-bps", type=float, default=5.0)
    ap.add_argument("--out", type=Path, help="defaults to journal/<id>.validator.json")
    a = ap.parse_args(argv)
    rec = run_gates(a.strategy.resolve(), a.data_dir, a.journal_dir, a.slip_bps, a.id)
    out = a.out or a.journal_dir / f"{rec['id']}.validator.json"
    out.write_text(json.dumps(rec, indent=2) + "\n")
    for g in rec["gates"]:
        print(f"{g['gate']}  {g['name']:<15} {g['result']:<5} {g['value']}   [{g['rule']}]")
    print(f"verdict: {rec['verdict']}  failed_gate: {rec['failed_gate']}  "
          f"N: {rec['n_trials_to_date']}  -> {out}")


if __name__ == "__main__":
    main()
