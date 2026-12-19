"""Market adapter: public, keyless, read-only sources.

- GeckoTerminal public API: new Solana pools with reserves, volume and swap counts.
- DexScreener public API: pairs per token (pool cross-check, quote-side liquidity, price).
- Solana public JSON-RPC: mint account (program, authorities, Token-2022 extensions) and
  largest token accounts. Only allow-listed read methods can be called.
Links, websites, socials and boost/promotion fields from providers are dropped on purpose.
"""
from __future__ import annotations

from .http import HttpError
from .util import CHAIN, fnum, parse_iso, redact_secret_text

GT = "https://api.geckoterminal.com/api/v2"
DS = "https://api.dexscreener.com"
TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
READ_ONLY_RPC_METHODS = frozenset({"getAccountInfo", "getMultipleAccounts", "getTokenLargestAccounts", "getTokenSupply", "getSlot"})
KNOWN_POOL_AUTHORITIES = {
    "5Q544fKrFoe6tsEbD7S8EmxGTJYAKtTVhAW5Q5pge4j1": "Raydium AMM v4 authority",
    "GpMZbSM2GgvTKHJirzeGfMFoaZ8UR2X7F4v8vHTvxFbL": "Raydium CPMM authority",
}


def _txns(t: dict | None) -> dict:
    out = {}
    for k, v in (t or {}).items():
        if isinstance(v, dict):
            out[k] = {kk: int(vv) for kk, vv in v.items() if isinstance(vv, (int, float))}
    return out


class MarketAdapter:
    def __init__(self, http, quote_mint: str, rpc_url: str, clock):
        self.http = http
        self.quote_mint = quote_mint
        self.rpc_url = rpc_url
        self.clock = clock

    # ---------- GeckoTerminal ----------
    def new_pools(self, pages: int = 1) -> list[dict]:
        out = []
        for p in range(1, pages + 1):
            j = self.http.get_json(f"{GT}/networks/solana/new_pools",
                                   {"page": p, "include": "base_token,quote_token,dex"})
            fetched = self.clock()
            inc = {i["id"]: i.get("attributes", {}) for i in j.get("included", [])}
            for d in j.get("data", []):
                o = self._gt_obs(d, inc, fetched)
                if o:
                    out.append(o)
        return out

    def _gt_obs(self, d: dict, inc: dict, fetched: float) -> dict | None:
        a, rel = d.get("attributes", {}), d.get("relationships", {})
        try:
            bid = rel["base_token"]["data"]["id"]
            qid = rel["quote_token"]["data"]["id"]
        except (KeyError, TypeError):
            return None
        bmint, qmint = bid.split("_", 1)[1], qid.split("_", 1)[1]
        if qmint == self.quote_mint:
            tid, tmint, tprice, qprice = bid, bmint, a.get("base_token_price_usd"), a.get("quote_token_price_usd")
        elif bmint == self.quote_mint:
            tid, tmint, tprice, qprice = qid, qmint, a.get("quote_token_price_usd"), a.get("base_token_price_usd")
        else:
            return None  # not quoted in the configured quote asset
        tprice, qprice = fnum(tprice), fnum(qprice)
        reserve = fnum(a.get("reserve_in_usd"))
        tok = inc.get(tid, {})
        return {
            "source": "geckoterminal", "fetched_at": fetched, "chain": CHAIN,
            "pool": a.get("address"), "venue": (rel.get("dex", {}).get("data") or {}).get("id"),
            "mint": tmint, "symbol": tok.get("symbol") or (a.get("name") or "?").split(" / ")[0],
            "token_decimals": tok.get("decimals"), "quote_mint": self.quote_mint,
            "pool_created_at": parse_iso(a.get("pool_created_at")),
            "reserve_usd": reserve, "token_price_usd": tprice, "quote_price_usd": qprice,
            "price_in_quote": (tprice / qprice) if tprice and qprice else None,
            "liquidity_quote_est": (reserve / 2 / qprice) if reserve and qprice else None,
            "volume_usd": {k: fnum(v) for k, v in (a.get("volume_usd") or {}).items()},
            "txns": _txns(a.get("transactions")),
        }

    # ---------- DexScreener ----------
    def token_pairs(self, mint: str) -> list[dict]:
        j = self.http.get_json(f"{DS}/token-pairs/v1/solana/{mint}")
        fetched = self.clock()
        out = []
        for p in j if isinstance(j, list) else j.get("pairs") or []:
            liq = p.get("liquidity") or {}
            out.append({
                "source": "dexscreener", "fetched_at": fetched, "pool": p.get("pairAddress"),
                "venue": p.get("dexId"), "base_mint": (p.get("baseToken") or {}).get("address"),
                "base_symbol": (p.get("baseToken") or {}).get("symbol"),
                "quote_mint": (p.get("quoteToken") or {}).get("address"),
                "price_native": fnum(p.get("priceNative")), "price_usd": fnum(p.get("priceUsd")),
                "liquidity_usd": fnum(liq.get("usd")), "liquidity_base": fnum(liq.get("base")),
                "liquidity_quote": fnum(liq.get("quote")),
                "volume_usd": {k: fnum(v) for k, v in (p.get("volume") or {}).items()},
                "txns": _txns(p.get("txns")),
                "created_at": (p["pairCreatedAt"] / 1000) if p.get("pairCreatedAt") else None,
            })
        return out

    def watch_observations(self, mints: list[str]) -> list[dict]:
        out = []
        for m in mints:
            for p in self.token_pairs(m):
                if p["base_mint"] != m or p["quote_mint"] != self.quote_mint:
                    continue
                out.append({
                    "source": "dexscreener", "fetched_at": p["fetched_at"], "chain": CHAIN,
                    "pool": p["pool"], "venue": p["venue"], "mint": m, "symbol": p["base_symbol"],
                    "token_decimals": None, "quote_mint": self.quote_mint,
                    "pool_created_at": p["created_at"], "reserve_usd": p["liquidity_usd"],
                    "token_price_usd": p["price_usd"], "quote_price_usd": None,
                    "price_in_quote": p["price_native"], "liquidity_quote_est": p["liquidity_quote"],
                    "volume_usd": p["volume_usd"], "txns": p["txns"],
                })
        return out

    # ---------- Solana JSON-RPC (read-only) ----------
    def rpc(self, method: str, params: list):
        if method not in READ_ONLY_RPC_METHODS:
            raise PermissionError(f"RPC method {method} is not allowed (read-only allow-list)")
        j = self.http.post_json(self.rpc_url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        if "error" in j:
            raise HttpError(redact_secret_text(f"RPC {method} error: {j['error'].get('message', j['error'])}"))
        return j["result"]

    def mint_info(self, mint: str) -> dict:
        res = self.rpc("getAccountInfo", [mint, {"encoding": "jsonParsed"}])
        v = res.get("value")
        fetched = self.clock()
        if not v:
            return {"exists": False, "fetched_at": fetched}
        data = v.get("data")
        parsed = data.get("parsed") if isinstance(data, dict) else None
        if not parsed or parsed.get("type") != "mint":
            return {"exists": True, "is_mint": False, "program": v.get("owner"), "fetched_at": fetched}
        info = parsed.get("info", {})
        return {"exists": True, "is_mint": True, "program": v.get("owner"),
                "decimals": info.get("decimals"), "supply": int(info.get("supply", 0)),
                "mint_authority": info.get("mintAuthority"),
                "freeze_authority": info.get("freezeAuthority"),
                "extensions": info.get("extensions") or [], "slot": res.get("context", {}).get("slot"),
                "fetched_at": fetched}

    def largest_accounts(self, mint: str) -> list[dict]:
        res = self.rpc("getTokenLargestAccounts", [mint])
        accts = res.get("value") or []
        owners = {}
        if accts:
            mres = self.rpc("getMultipleAccounts", [[a["address"] for a in accts], {"encoding": "jsonParsed"}])
            for a, v in zip(accts, mres.get("value") or []):
                try:
                    owners[a["address"]] = v["data"]["parsed"]["info"]["owner"]
                except (TypeError, KeyError):
                    owners[a["address"]] = None
        return [{"address": a["address"], "amount": int(a["amount"]), "owner": owners.get(a["address"])}
                for a in accts]
