# Sanhar desk - Release 1 (watch-only)

Solana meme-token watch desk with six roles: Spotter, Researcher, Challenger, Risk Manager, Order Operator and Recorder.
**Execution is locked in code.** There is no signing code, no key or seed handling and no
transaction submission. Plans stop at SIZED with a readable, non-executable order preview.
Everything here is information, not financial advice. Treat every token as high risk.

## Web terminal (GitHub Pages)

Live: https://sdrprime.github.io/sanhar-desk/

A static, read-only terminal in `docs/` (plain HTML, CSS and JS, no build step). It renders the bundled
`docs/snapshot.json`: status with the EXECUTION LOCKED badge, feed freshness, signal tape, researched tokens
with verdicts and veto reasons, candidates, plan review, plans and order previews (labeled not executable and
not financial advice), the role timeline, and the operator settings. Its command bar accepts STATUS,
CANDIDATES, REVIEW <id>, HISTORY and HELP; PAUSE tells you to run `./desk pause` locally.
It has no wallet connect, no signing and no key input, and links only to DexScreener and GeckoTerminal pair pages.

## Run locally
    git clone https://github.com/sdrPrime/sanhar-desk.git && cd sanhar-desk
    python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt   # pytest only; runtime is stdlib
    cp config.example.toml config.toml        # all operator values are PLACEHOLDERS
    ./desk config-check
    ./desk watch --cycles 2 --interval 30      # bounded: max 10 cycles, then exits (no daemon)
    ./desk status | candidates | review <plan_id> | history [--limit N] [--plan ID]
    ./desk pause --reason "..."  /  ./desk resume
    ./desk replay                              # labeled synthetic acceptance fixtures, separate journal
    .venv/bin/pytest -q

## Refresh the web snapshot
The site is a snapshot; it does not update by itself. To refresh it:
    ./desk watch --cycles 2 --interval 30      # optional: collect fresh data first
    python3 scripts/build_snapshot.py          # rewrites docs/snapshot.json from the journal + ./desk status
    git add docs/snapshot.json && git commit -m "Refresh web snapshot" && git push
GitHub Pages redeploys from `main` automatically. (`config.toml` and `data/` are git-ignored and never published.)

Optional: a scheduled GitHub Actions workflow could run the watch and rebuild the snapshot on a timer.
None is included, because a scheduled job would commit public market snapshots on its own and the public
RPC is often rate-limited; refresh manually unless you decide to add one.

## Data sources (public, keyless, read-only)
- GeckoTerminal new pools (discovery: reserves, volume, swap counts, pool age)
- DexScreener token pairs (second-source pool check, quote-side liquidity, price). Links, socials and boost/promotion fields are dropped.
- Jupiter lite **quote** endpoint only (entry, reference and hypothetical exit quotes). No swap endpoint.
- Public Solana RPC, allow-listed read methods only: getAccountInfo, getMultipleAccounts, getTokenLargestAccounts, getSlot.
No boosts, promotion feeds, social chatter or referral links are used.

## Pipeline
SPOTTER (signals, dedupe by signal id = hash of chain, pool, kind, event key) -> RESEARCHER (mint/pool/program/data age,
entry + exit quotes, falsifiable thesis) -> CHALLENGER (raw evidence first; copied ticker, depth vs reported liquidity,
stale quotes, price conflict, authorities, Token-2022 extensions, holder concentration; veto with remedy) ->
RISK MANAGER (caps: order budget, usable balance after reserve/fees, token exposure, daily loss allowance (UTC reset);
re-quotes at final size; may reduce or block, never raise) -> ORDER OPERATOR (preview only) -> RECORDER (reports).
The coordinator enforces transitions (sanhar_desk/state.py); roles only return results.

## Execution lock (evidence)
- sanhar_desk/execution.py: EXECUTION_LOCKED constant; LockedExecutionAdapter raises ExecutionLocked on every call.
- sanhar_desk/state.py: AWAITING_SIGNATURE, SUBMITTING, UNRESOLVED, CONFIRMED raise ExecutionLocked for every role.
- sanhar_desk/config.py: execution.enabled and secret-looking keys are rejected.
- sanhar_desk/market.py: RPC allow-list rejects sendTransaction and other writes.
- tests/test_execution_locked.py proves all of the above and scans the source for signing/submit code.

## Journal
data/journal.jsonl: append-only, hash-chained, fsync per event; tampering is detected; sensitive keys are redacted.
A journal write failure halts progression. State (plans, seen signals, baselines, pause) is rebuilt from it on start.

## Known Release 1 gaps
No Grok-model reasoning in roles (deterministic rules); no real wallet balance (preview_balance placeholder);
version bump on changed terms is reported, not automated; true chain-event (tx signature) identity is not available
from aggregated feeds; REPORT_CHANNEL not wired (stdout only); approval screen / signing / submission intentionally absent.
