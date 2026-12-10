# Build prompt (adapted Listing 12)

Paste this into Claude Code on the Linode, as the `research` user, inside `/srv/claude-fund`:

```
The six pages of the paper are in docs/paper/ and our agreed changes are in
docs/BUILD_PLAN.md. Read both first. Where they disagree, BUILD_PLAN.md wins.

Build the system one section at a time, following the instruction at the end of
each section as adapted in BUILD_PLAN.md. Stop for my approval after each step.
Paper trading on the Bybit testnet only. Never ask for my keys; read them from the
environment. Never edit anything under /etc/claude-fund.

Start with Step 1 (Section II). Show me each file before you save it.
```
