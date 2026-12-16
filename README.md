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

### Scheduled (GitHub Actions)
`.github/workflows/refresh-snapshot.yml` refreshes the site on a schedule: cron `*/30 * * * *` (about every
30 minutes) and manually from the Actions tab ("Refresh web snapshot" -> "Run workflow").
Each run checks out `main`, sets up Python 3.13, copies `config.example.toml` to `config.toml`, starts from an
empty journal, runs `./desk watch --cycles 2 --interval 30`, rebuilds `docs/snapshot.json`, and commits it as
`github-actions[bot]` with the message `Refresh web snapshot [skip ci]` only if it changed. Runs never overlap
(concurrency group), the job times out after 10 minutes, permissions are `contents: write` only, and no secrets are used.

Journal across runs: nothing is carried over. Every run is a fresh bounded watch, so each snapshot shows only that
run's signals, researched tokens and verdicts. No raw journal is committed. The snapshot keeps a small rolling
summary of the last 48 refreshes (time and counts) in its `history` field.

The terminal shows the snapshot time and data age, and flags **STALE DATA** when the snapshot is more than 90 minutes old.

Caveats: GitHub may delay scheduled runs, especially at busy times. GitHub disables scheduled workflows in public
repos after 60 days without repository activity; if refreshes stop, re-enable the workflow in the Actions tab.
The public Solana RPC often rate-limits (HTTP 429), including from GitHub runners, so holder checks can show as failed.

### Manual (local)
    ./desk watch --cycles 2 --interval 30      # optional: collect fresh data first
    python3 scripts/build_snapshot.py          # rewrites docs/snapshot.json from the journal + ./desk status
    git add docs/snapshot.json && git commit -m "Refresh web snapshot" && git push
GitHub Pages redeploys from `main` automatically. (`config.toml` and `data/` are git-ignored and never published.)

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
