# claude-fund: build plan and decisions

This repository builds the system described in *How to Build a One-Person Hedge Fund
on Claude* (six pages in `docs/paper/`). The paper is the spec. **Where this file
disagrees with the paper, this file wins.** Every Claude session working on this repo
reads this file before acting.

Agreed with the operator on 2026-12-07.

## 1. Operator decisions

| Topic | Decision |
|---|---|
| Market | Crypto, **Bybit USDT perpetuals** (linear contracts) |
| Exchange library | **ccxt** everywhere (REST + websockets via ccxt's built-in pro API) |
| Paper trading | **Bybit testnet** through ccxt sandbox mode. No mainnet keys on this server. |
| Hosting | One dedicated **Linode** (Ubuntu 24.04), not Anthropic's cloud |
| How it is built | Claude Code runs **on the Linode** as the `research` user; the operator pastes each step |
| Claude auth | **Anthropic Console API key** (`ANTHROPIC_API_KEY`), with a spend limit |
| Models | **Opus 5.5 replaces Fable 5.2** everywhere. Quant Developer on **Sonnet 5.5** |
| Hourly seats | Risk Officer and Ops Monitor are **plain scripts**; a model is called only on a breach |
| Approvals | Stop for operator approval after every step. Promote nothing past paper without the operator's signature |

## 2. Agent roster (replaces paper Table III)

Pin full model IDs so behaviour does not change when aliases move.

| Agent | Model (`model:`) | Effort | Runs |
|---|---|---|---|
| Orchestrator | `claude-opus-5-5` | high | morning brief, on demand |
| Alpha Researcher | `claude-opus-5-5` | xhigh | nightly 00:00 UTC |
| Quant Developer | `claude-sonnet-5-5` | high | on demand |
| Validator | `claude-opus-5-5` | xhigh | after every backtest; weekly re-test Sun 04:00 UTC |
| Risk Officer | script hourly → `claude-sonnet-5-5` medium only on breach | | hourly |
| Ops Monitor | script hourly → `claude-haiku-5-5` low only on failure | | hourly |

The Validator (Opus) and Quant Developer (Sonnet) are on different models, which keeps
the paper's "no shared blind spots" rule after Fable was removed.

## 3. Server layout (new; not in the paper)

| Path / user | Purpose | Who can write |
|---|---|---|
| `<operator>` user | the human; sudo | — |
| `research` user | runs Claude Code and all agents; **no sudo, no exchange keys** | — |
| `engine` user | runs the execution plane; holds testnet keys; no login shell | — |
| `/srv/claude-fund` | this Git repo | research |
| `/etc/claude-fund/limits.toml` | **canonical** risk limits; the engine loads only this file | root / operator |
| `/etc/claude-fund/approvals/` | operator signatures (`H-xxxx.approved`) for promotions | root / operator |
| `/etc/claude-fund/research.env` | `ANTHROPIC_API_KEY` | root (research reads) |
| `/etc/claude-fund/engine.env` | Bybit **testnet** key/secret | root (engine reads) |
| `/var/lib/claude-fund/KILL` | kill switch file (paper Listing 8) | fund group |
| `/var/lib/claude-fund-engine/` | engine-private state, incl. the kill latch | engine |

Why: the paper's hook (Listing 7) only blocks the `Edit` and `Write` tools, so an agent
could still change `risk/` through `Bash`. File ownership closes that at the OS level.
`risk/limits.toml` in the repo is a reviewed **mirror** of the `/etc` file; drift
between them is reported in the morning brief.

**Kill switch latches.** When the engine sees `KILL` it cancels all orders, writes a
latch file in its own private state dir, and exits. It will not start again until the
operator removes the latch, so an agent deleting `KILL` cannot restart trading.

## 4. Scheduling (replaces cloud scheduled tasks)

Cloud scheduled tasks can't see this server's `data/`, so Listing 10 runs as
**systemd timers** on the Linode, all in UTC (the operator is UTC+2):

| UTC | Local | Job |
|---|---|---|
| 00:00 daily | 02:00 | Alpha Researcher: nightly research |
| 03:00 daily | 05:00 | Validator: gate new strategies |
| 06:00 daily | 08:00 | Orchestrator: morning brief |
| hourly | | Risk + Ops scripts (model only on breach) |
| Sun 04:00 | Sun 06:00 | Validator: re-test live strategies |

Headless runs use `claude -p` as `research`, with `EnvironmentFile=/etc/claude-fund/research.env`,
an explicit tool allow-list, `--permission-mode dontAsk`, `--permission-prompts none`, and a
`--max-budget-usd` cap per run. Do **not** use `--bare` (it skips the project hooks).
The Console spend limit is the outer cap.

## 5. Paper changes by section

### Section II: research plane (Step 1)
- Listing 2 layout, plus `docs/` (this file and the paper pages) and `setup/`.
- `research/backtest.py` stays the single shared backtester.
- `.claude/settings.json` hook matcher covers `Edit|Write|Bash`; the guard also blocks
  Bash commands that touch `risk/`, `.env`, or `/etc/claude-fund`.
- Before writing agent files, check the current Claude Code subagent frontmatter fields
  (`name`, `description`, `tools`, `model`, `effort`, ...). Show each file to the operator
  before saving it.

### Section III: discovery loop and gates (Step 2)
- Crypto trades 365 days a year: annualise with √365 for daily bars, or √(bars per year)
  for intraday bars. Never √252.
- Costs: taker fee from ccxt market info + slippage, ×2 for the cost gate, **plus funding
  payments** on every perpetual position at each 8-hour funding time.
- Table IV gates unchanged. Short crypto history makes the DSR gate strict (about 6–7
  years of perpetual history). Keep N (trials) small and every hypothesis well-reasoned.
- Sanity run on **buy-and-hold BTC/USDT perpetual** instead of SPY.

### Section IV: data, signals, connectors (Step 3)
- Market data from Bybit **mainnet public endpoints** (real prices). Orders go to the
  **testnet only**. Testnet prices and liquidity are not real, so paper P&L is also
  simulated against mainnet prices and the two are compared. Evaluate Bybit demo trading
  (mainnet prices) as an alternative to the testnet at this step.
- No splits/dividends in crypto. Instead handle: ticker migrations and token swaps,
  contract-size prefixes (e.g. `1000PEPE`), quote currency (USDT), and exchange outages.
- Survivorship: ccxt lists only live markets, so delisted perpetuals need an archive.
  Check whether Bybit's public data archive covers them before building the universe.
- Data checks for a 24/7 market: no gap longer than one bar, jump flags, no negative
  volume, timestamps strictly increasing UTC.
- CLAUDE.md (Listing 6) rewritten with these rules. Research agents get **no** exchange
  connector or trading tool.
- Table V: verify each repo exists and check its licence before reusing anything.
  `alpacahq/alpaca-mcp-server` is not used.

### Section V: execution plane (Step 4)
- Sizing eq. (12) in Python, with volatility annualised on 365 days.
- Rust crate `engine`: Listing 9 pre-trade check, property tests, latency benchmark,
  loader for `/etc/claude-fund/limits.toml`. Add per-symbol max leverage, max open
  positions, and exchange minimum order size / precision (from ccxt markets).
  `daily_loss_halt` resets at 00:00 UTC.
- The live path is Python + ccxt. The FPGA tier is out of scope; retail crypto
  exchanges are reachable only over their APIs. Do not connect the engine to any
  account at this step.

### Section VI: going live, 24/7 (Step 5)
- Timers from section 4 above; morning brief (Listing 11) written to `journal/` and pushed.
- Promotion past paper requires `/etc/claude-fund/approvals/<id>.approved`, created by the
  operator. Stop after the first brief.
- API-key exposure: headless runs load `ANTHROPIC_API_KEY` from `research.env` into the
  process environment, so any Bash call (`env`, `printenv`, `cat /proc/self/environ`) can
  print it, and the guard's string matching does not stop that. Close this before the
  timers go live, e.g. keep the key out of the Bash tool's environment, and rely on the
  Console spend limit and a key scoped to this server as the backstop.

## 6. Build steps

| Step | Builds | Ends with |
|---|---|---|
| 0 | Linode hardened, users, toolchains, repo cloned | operator approval |
| 1 | Paper §II (folders, agents, skill) | operator approval |
| 2 | Paper §III (backtester, tests, gates, BTC run) | operator approval |
| 3 | Paper §IV (ccxt data pipeline, checks, CLAUDE.md, hook, testnet) | operator approval |
| 4 | Paper §V (sizing, Rust engine, limits) | operator approval |
| 5 | Paper §VI (timers, brief, kill switch, signatures) | first brief, then stop |

Nothing in this project is investment advice. Paper/testnet trading only.
