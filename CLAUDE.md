# CLAUDE.md: claude-fund

Read docs/BUILD_PLAN.md before acting. Where it disagrees with the paper in
docs/paper/, BUILD_PLAN.md wins. (Interim file; the full constitution is written at Step 3.)

## Mission
Find strategies that pass every gate in .claude/skills/backtest-gates.
Paper trade on the Bybit testnet only.

## Hard rules
- Never place an order. Research agents have no exchange connector or trading tool.
- Never promote anything past paper without the operator's signature file
  /etc/claude-fund/approvals/<id>.approved. Agents never create it.
- Never edit risk/, any .env file, or anything under /etc/claude-fund. Never print or copy secrets.
- Never ask the operator for keys; read them from the environment.
- research/backtest.py is the only backtester.
- Every claim cites a file in data/ or journal/.
- Log every hypothesis, passed or failed. n_trials_to_date never goes down.
- All timestamps are UTC.

## Handoffs
Agents never message each other. Each handoff is a JSON file:
journal/<id>.<author>.json with id, author, hypothesis, inputs, verdict,
failed_gate, n_trials_to_date, ts (UTC ISO-8601). Ids are H-0001, H-0002, ...
Briefs are journal/brief-YYYY-MM-DD.json.

## Vocabulary
"approved" = passed all seven gates (Table IV). Means paper trading only until signed.
