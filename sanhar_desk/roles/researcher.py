"""RESEARCHER: verifies mint, pool, quote token, token program and data age; gets entry and
hypothetical exit quotes; writes a falsifiable thesis. Cannot override a CHALLENGER veto."""
from __future__ import annotations
from dataclasses import dataclass

from ..http import HttpError
from ..market import TOKEN_2022, TOKEN_PROGRAM
from ..util import short
from .spotter import describe


@dataclass(frozen=True)
class ResearchInput:
    plan_id: str
    version: int
    signal: dict
    observation: dict
    size_base_units: int
    quote_mint: str
    quote_symbol: str
    quote_decimals: int
    slippage_bps: int
    plan_ttl_minutes: float
    stop_loss_pct: float
    take_profit_pct: float
    min_quote_depth: float


def price_metrics(ref, entry, exit_q, qdec: int, tdec) -> dict:
    m = {"impact_pct": None, "round_trip_loss_pct": None, "route_price_quote_per_token": None}
    if ref and entry and ref["out_amount"] > 0 and entry["in_amount"] > 0:
        r_ref = ref["out_amount"] / ref["in_amount"]
        r_ent = entry["out_amount"] / entry["in_amount"]
        m["impact_pct"] = round(max(0.0, (1 - r_ent / r_ref) * 100), 4)
        if tdec is not None:
            m["route_price_quote_per_token"] = (ref["in_amount"] / 10 ** qdec) / (ref["out_amount"] / 10 ** tdec)
    if entry and exit_q and entry["in_amount"] > 0:
        m["round_trip_loss_pct"] = round((1 - exit_q["out_amount"] / entry["in_amount"]) * 100, 4)
    return m


def gather_quotes(routing, quote_mint: str, mint: str, size: int, slippage: int) -> dict:
    ref, e1 = routing.quote(quote_mint, mint, max(size // 100, 10_000), slippage)
    entry, e2 = routing.quote(quote_mint, mint, size, slippage)
    exit_q, e3 = (None, "no entry quote, exit not checked")
    if entry:
        exit_q, e3 = routing.quote(mint, quote_mint, entry["out_amount"], slippage)
    for q, side in ((ref, "BUY"), (entry, "BUY"), (exit_q, "SELL")):
        if q:
            q["side"] = side
    return {"reference": ref, "entry": entry, "exit": exit_q,
            "errors": {k: v for k, v in (("reference", e1), ("entry", e2), ("exit", e3)) if v}}


def research(inp: ResearchInput, market, routing, clock) -> dict:
    t0 = clock()
    s, o = inp.signal, inp.observation
    ev = {"plan_id": inp.plan_id, "version": inp.version, "collected_at": t0, "mint": s["mint"],
          "pool": s["pool"], "symbol": s.get("symbol"), "quote_mint": inp.quote_mint,
          "observation": o, "errors": []}
    try:
        ev["mint_info"] = market.mint_info(s["mint"])
    except HttpError as e:
        ev["mint_info"] = None
        ev["errors"].append(f"mint lookup failed: {e}")
    try:
        pairs = market.token_pairs(s["mint"])
    except HttpError as e:
        pairs = []
        ev["errors"].append(f"pair lookup failed: {e}")
    ev["pairs"] = pairs
    ours = next((p for p in pairs if p["pool"] == s["pool"]), None)
    oriented = bool(ours and ours["base_mint"] == s["mint"] and ours["quote_mint"] == inp.quote_mint)
    ev["pool_check"] = {
        "found_in_second_source": ours is not None,
        "venue": ours["venue"] if ours else o.get("venue"),
        "quote_matches": bool(ours and inp.quote_mint in (ours["quote_mint"], ours["base_mint"])),
        "base_matches": bool(ours and s["mint"] in (ours["base_mint"], ours["quote_mint"])),
        "oriented": oriented,
        "liquidity_quote": (ours["liquidity_quote"] if oriented else
                            (ours["liquidity_base"] if ours and ours["base_mint"] == inp.quote_mint else o.get("liquidity_quote_est"))),
        "liquidity_usd": ours["liquidity_usd"] if ours else o.get("reserve_usd"),
        "price_native": ours["price_native"] if oriented else o.get("price_in_quote"),
    }
    mi = ev["mint_info"] or {}
    program = mi.get("program")
    ev["token_program"] = program
    ev["token_program_known"] = program in (TOKEN_PROGRAM, TOKEN_2022)
    ev["data_age"] = {"observation_age_s": round(t0 - o["fetched_at"], 1),
                      "pool_age_min": round((t0 - o["pool_created_at"]) / 60, 1) if o.get("pool_created_at") else None}
    tdec = mi.get("decimals", o.get("token_decimals"))
    ev["token_decimals"] = tdec
    q = gather_quotes(routing, inp.quote_mint, s["mint"], inp.size_base_units, inp.slippage_bps)
    ev["quotes"] = q
    ev["metrics"] = price_metrics(q["reference"], q["entry"], q["exit"], inp.quote_decimals, tdec)
    pn, rp = ev["pool_check"]["price_native"], ev["metrics"]["route_price_quote_per_token"]
    ev["metrics"]["price_divergence_pct"] = round(abs(rp - pn) / pn * 100, 3) if pn and rp else None
    exit_ok = bool(q["exit"] and q["exit"]["out_amount"] > 0)
    size_ui = inp.size_base_units / 10 ** inp.quote_decimals
    expiry = t0 + inp.plan_ttl_minutes * 60
    stop_value = size_ui * (1 - inp.stop_loss_pct / 100)
    thesis = {
        "plan_id": inp.plan_id, "version": inp.version,
        "reason": f"{s['kind']}: {describe(s)} on {s.get('venue') or '?'}",
        "invalidation": (f"Invalid if quote-side liquidity on pool {short(s['pool'])} falls below "
                         f"{inp.min_quote_depth} {inp.quote_symbol}, or a fresh exit quote for the position "
                         f"returns less than {stop_value:.6f} {inp.quote_symbol}."),
        "expiry": expiry,
        "exit_plan": {
            "trigger": "value of the position measured by a fresh exit quote, in the quote asset",
            "stop_value_quote": round(stop_value, 9),
            "target_value_quote": round(size_ui * (1 + inp.take_profit_pct / 100), 9),
            "time_stop": expiry,
            "exit_quote_now": (q["exit"]["out_amount"] / 10 ** inp.quote_decimals) if exit_ok else None,
            "exit_min_out_now": (q["exit"]["min_out"] / 10 ** inp.quote_decimals) if exit_ok else None,
            "exit_quote_time": q["exit"]["fetched_at"] if exit_ok else None,
            "note": "Alerts only. Liquidity can vanish; an alert does not guarantee an exit.",
        },
        "exit_verified": exit_ok,
        "under_review_reason": None if exit_ok else f"exit unverified: {q['errors'].get('exit', 'no exit quote')}",
    }
    return {"evidence": ev, "thesis": thesis}
