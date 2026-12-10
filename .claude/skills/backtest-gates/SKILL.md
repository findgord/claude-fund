---
name: backtest-gates
description: Runs the seven validation gates (Table IV) on one strategy file and writes a verdict to journal/. Use before any strategy enters the registry, and for the weekly re-test.
---
# Backtest gates

Run these steps in order. Do not skip, reorder, or soften any of them.

1. Run the strategy only through research/backtest.py. If the file brings its own
   backtester, fill logic, or cost model, it fails gate 1.
2. Set N = n_trials_to_date: the number of distinct hypothesis ids in journal/ that
   have reached a backtest, including this one. Every parameter variant is its own id.
   N never goes down.
3. Compute every gate below.
   - Costs = taker fee from ccxt market info + slippage, plus funding payments on every
     open perpetual position at each 8-hour funding time.
   - Gates 3 to 7 use 2× fee and slippage. Funding is charged at its actual rate, not doubled.
   - Annualise Sharpe with √365 for daily bars, or √(bars per year) for intraday bars
     (8,760 for 1h). Never √252. Years Y = calendar days / 365.

| # | Gate | Test | Pass rule |
|---|---|---|---|
| 1 | No look-ahead | Fill at next bar's open; recomputing the signal on data cut off at each test bar gives the same signal | Shift test passes |
| 2 | Sample size | Round-trip trades, full sample | ≥ 100 |
| 3 | Costs | Net return at 2× costs, incl. funding | Still profitable (> 0) |
| 4 | Unseen data | Last 30% of bars, held out | Sharpe ≥ 0.5 |
| 5 | Walk-forward | Six rolling windows | Profitable in ≥ 5 of 6 |
| 6 | Significance | t ≈ SR·√Y, eq. (2) | t > 3.0 |
| 7 | Selection bias | Deflated Sharpe, eq. (4), N from step 2 | DSR ≥ 0.95 |

4. Write journal/<id>.validator.json with: id, author ("validator"), strategy path,
   inputs (data files with sha256), gates (gate, value, rule, PASS/FAIL for each),
   verdict (APPROVE/REJECT), failed_gate (first failure or null), n_trials_to_date,
   ts (UTC ISO-8601). Record all seven gates even after one fails.
5. APPROVE only if all seven pass. Approval means paper trading only.
