"""RISK MANAGER: caps and limits. May reduce size or block. Cannot raise the cap, cannot sign."""
from __future__ import annotations
from dataclasses import dataclass

from .researcher import gather_quotes, price_metrics


@dataclass(frozen=True)
class RiskInput:
    plan_id: str
    version: int
    mint: str
    quote_mint: str
    quote_decimals: int
    token_decimals: int | None
    challenger_passed: bool
    balance: float
    balance_source: str
    committed_exposure_token: float
    reserved: float
    realized_loss_today: float
    open_plans: int
    max_order_debit: float
    max_token_exposure: float
    daily_loss_limit: float
    max_open_plans: int
    max_price_impact_pct: float
    max_spread_pct: float
    max_slippage_bps: int
    network_reserve: float
    est_network_fee: float
    min_order: float


def assess(inp: RiskInput, routing, clock) -> dict:
    d = 10 ** inp.quote_decimals
    out = {"plan_id": inp.plan_id, "version": inp.version, "assessed_at": clock(), "decision": None,
           "reasons": [], "reductions": [],
           "loss_measurement": {"asset": "quote asset", "realized_loss_today_incl_fees": inp.realized_loss_today,
                                "reset": "daily at 00:00 UTC", "limit": inp.daily_loss_limit},
           "open_exposure": {"token": inp.committed_exposure_token, "reserved": inp.reserved},
           "balance": {"value": inp.balance, "source": inp.balance_source}}
    if not inp.challenger_passed:
        out.update(decision="BLOCK", reasons=["no CHALLENGER pass for this version"])
        return out
    if inp.open_plans >= inp.max_open_plans:
        out.update(decision="DEFER", reasons=[f"open plans {inp.open_plans} >= max {inp.max_open_plans}"])
        return out
    caps = {
        "max_order_debit": inp.max_order_debit,
        "usable_balance": inp.balance - inp.network_reserve - inp.est_network_fee - inp.reserved,
        "token_exposure_room": inp.max_token_exposure - inp.committed_exposure_token,
        "daily_loss_allowance": inp.daily_loss_limit - inp.realized_loss_today,
    }
    cap = max(0.0, min(caps.values()))
    out["caps"] = {k: round(v, 9) for k, v in caps.items()}
    out["cap"] = round(cap, 9)
    binding = min(caps, key=caps.get)
    if cap < inp.max_order_debit - 1e-12:
        out["reductions"].append(f"capped by {binding} to {cap:.6f}")
    if cap < inp.min_order:
        out.update(decision="BLOCK", reasons=[f"cap {cap:.6f} below minimum order {inp.min_order} ({binding})"])
        return out
    size = cap
    quotes, met = None, None
    for _ in range(5):
        quotes = gather_quotes(routing, inp.quote_mint, inp.mint, int(size * d), inp.max_slippage_bps)
        met = price_metrics(quotes["reference"], quotes["entry"], quotes["exit"], inp.quote_decimals, inp.token_decimals)
        if met["impact_pct"] is None:
            out.update(decision="BLOCK", reasons=[f"no entry quote at size {size:.6f}: {quotes['errors']}"])
            return out
        if met["impact_pct"] <= inp.max_price_impact_pct:
            break
        out["reductions"].append(f"price impact {met['impact_pct']}% > {inp.max_price_impact_pct}% at {size:.6f}; halved")
        size = size / 2
        if size < inp.min_order:
            out.update(decision="BLOCK", reasons=[f"price impact too high even near minimum order {inp.min_order}"])
            return out
    else:
        out.update(decision="BLOCK", reasons=["price impact stayed above the limit"])
        return out
    if not quotes["exit"]:
        out.update(decision="BLOCK", reasons=[f"no exit quote at final size: {quotes['errors'].get('exit')}"])
        return out
    floor = size * (1 - inp.max_spread_pct / 100)
    exit_ui = quotes["exit"]["out_amount"] / d
    if exit_ui < floor:
        out.update(decision="BLOCK", reasons=[f"exit quote {exit_ui:.6f} below floor {floor:.6f}"])
        return out
    assert size <= cap + 1e-12 and cap <= inp.max_order_debit + 1e-12, "risk may never raise the approved cap"
    out.update(decision="SIZE", final_size=round(size, 9), reduced=size < inp.max_order_debit - 1e-12,
               metrics=met, quotes=quotes, exit_floor=round(floor, 9),
               reasons=[f"sized at {size:.6f}, impact {met['impact_pct']}%, round trip {met['round_trip_loss_pct']}%"])
    return out
