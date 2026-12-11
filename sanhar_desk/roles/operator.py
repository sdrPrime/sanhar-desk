"""ORDER OPERATOR (Release 1): builds a readable ORDER PREVIEW only.

No transaction is built, decoded, signed or submitted. Execution is locked (see execution.py).
The operator has no rule-edit permission.
"""
from __future__ import annotations
from dataclasses import dataclass

from ..execution import LOCK_REASON
from ..util import iso

MIN_OUT_TOLERANCE = 0.01


@dataclass(frozen=True)
class PreviewInput:
    plan: dict
    risk: dict
    journaled: bool
    quote_symbol: str
    quote_decimals: int
    max_quote_age_seconds: float
    est_network_fee: float
    now: float


def build_preview(inp: PreviewInput, routing, clock) -> dict:
    p, r = inp.plan, inp.risk
    v = p["version"]
    problems = []
    att = p.get("attestations", {})
    for role in ("spotter", "researcher", "challenger", "risk_manager"):
        if att.get(role) != v:
            problems.append(f"missing {role} attestation for v{v}")
    if not inp.journaled:
        problems.append("plan not durably journaled")
    if inp.now >= p["expires_at"]:
        problems.append("plan expired")
    if r.get("decision") != "SIZE":
        problems.append("risk decision is not SIZE")
    if problems:
        return {"status": "BLOCKED", "problems": problems, "executable": False}
    d = 10 ** inp.quote_decimals
    approved = r["quotes"]["entry"]
    fresh, err = routing.quote(approved["input_mint"], approved["output_mint"], approved["in_amount"], approved["slippage_bps"])
    status = "PREVIEW_READY"
    if not fresh:
        status, problems = "TERMS_CHANGED", [f"refresh quote failed: {err}"]
        fresh = approved
    elif fresh["min_out"] < approved["min_out"] * (1 - MIN_OUT_TOLERANCE):
        status = "TERMS_CHANGED"
        problems.append("refreshed minimum output is worse than the sized plan; a new plan version is needed")
    age = clock() - fresh["fetched_at"]
    if age > inp.max_quote_age_seconds:
        status = "TERMS_CHANGED"
        problems.append(f"quote age {age:.0f}s exceeds {inp.max_quote_age_seconds}s")
    sym = p["instrument"].get("symbol") or "TOKEN"
    tdec = p["instrument"].get("token_decimals")
    td = 10 ** tdec if tdec is not None else None
    ex = r["quotes"]["exit"]
    exit_plan = (p.get("thesis") or {}).get("exit_plan", {})
    lines = [
        "ORDER PREVIEW - NOT EXECUTABLE (execution locked in Release 1)",
        f"Plan {p['plan_id']} v{v}   BUY {sym}   mint {p['instrument']['mint']}",
        f"Pool {p['instrument']['pool']} on {p['instrument'].get('venue')}",
        f"Pay (max debit): {fresh['in_amount'] / d:.6f} {inp.quote_symbol}  + est. network fee {inp.est_network_fee} {inp.quote_symbol}",
        (f"Receive (est.): {fresh['out_amount'] / td:,.4f} {sym}   minimum {fresh['min_out'] / td:,.4f} {sym}"
         if td else f"Receive (est.): {fresh['out_amount']} base units   minimum {fresh['min_out']}"),
        f"Slippage limit: {fresh['slippage_bps']} bps   Route: {' > '.join(fresh['route'])}   price impact {r['metrics']['impact_pct']}%",
        f"Quote age: {max(0.0, age):.1f}s (slot {fresh.get('context_slot')})",
        "Recipient: not set (no wallet wired in Release 1)",
        f"Exit check now: sell quote {ex['out_amount'] / d:.6f} {inp.quote_symbol} (min {ex['min_out'] / d:.6f}); "
        f"stop below {exit_plan.get('stop_value_quote')} / target {exit_plan.get('target_value_quote')} {inp.quote_symbol}",
        f"Expires: {iso(p['expires_at'])}",
        f"Status: {status}. {LOCK_REASON}",
        "Information only, not financial advice. Treat every meme token as high risk.",
    ]
    return {"status": status, "problems": problems, "quote": fresh, "text": "\n".join(lines), "executable": False}
