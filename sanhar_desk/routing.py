"""Routing adapter: Jupiter public quote endpoint (keyless, read-only). Quotes only.

This adapter never requests a swap transaction. It only calls the /quote endpoint.
"""
from __future__ import annotations

from .http import HttpError

JUPITER_QUOTE_URL = "https://lite-api.jup.ag/swap/v1/quote"


class RoutingAdapter:
    def __init__(self, http, clock):
        self.http = http
        self.clock = clock

    def quote(self, input_mint: str, output_mint: str, amount: int, slippage_bps: int):
        """Return (quote_dict, None) or (None, error_text). Amount is in input base units."""
        amount = int(amount)
        if amount <= 0:
            return None, "amount must be positive"
        try:
            j = self.http.get_json(JUPITER_QUOTE_URL, {
                "inputMint": input_mint, "outputMint": output_mint, "amount": str(amount),
                "slippageBps": int(slippage_bps), "swapMode": "ExactIn",
                "restrictIntermediateTokens": "true"})
        except HttpError as e:
            return None, f"no quote ({e})"
        if not isinstance(j, dict) or "outAmount" not in j:
            return None, f"no route ({(j or {}).get('error') or (j or {}).get('errorCode') or 'unknown'})"
        fees, route = [], []
        for step in j.get("routePlan") or []:
            si = step.get("swapInfo") or {}
            route.append(si.get("label") or "?")
            fees.append({"label": si.get("label"), "fee_mint": si.get("feeMint"),
                         "fee_amount": int(si.get("feeAmount") or 0)})
        return {"provider": "jupiter-lite", "input_mint": input_mint, "output_mint": output_mint,
                "in_amount": int(j["inAmount"]), "out_amount": int(j["outAmount"]),
                "min_out": int(j.get("otherAmountThreshold") or 0), "slippage_bps": j.get("slippageBps"),
                "raw_price_impact_pct": j.get("priceImpactPct"), "route": route, "fees": fees,
                "context_slot": j.get("contextSlot"), "fetched_at": self.clock()}, None
