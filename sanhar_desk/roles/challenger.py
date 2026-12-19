"""CHALLENGER: reads raw evidence first, independently checks the thesis, can veto."""
from __future__ import annotations
from dataclasses import dataclass

from ..http import HttpError
from ..market import KNOWN_POOL_AUTHORITIES
from ..util import short

BAD_EXTENSIONS = {
    "transferFeeConfig": "transfer fee",
    "transferHook": "transfer hook",
    "nonTransferable": "non-transferable",
    "permanentDelegate": "permanent delegate",
    "defaultAccountState": "default account state frozen",
    "pausableConfig": "pausable",
    "confidentialTransferMint": "confidential transfers",
}


@dataclass(frozen=True)
class ChallengeInput:
    plan_id: str
    version: int
    evidence: dict
    thesis: dict
    known_tickers: dict
    min_pool_age_minutes: float
    min_quote_depth: float
    max_quote_age_seconds: float
    max_spread_pct: float
    max_price_divergence_pct: float
    max_top_holder_pct: float
    max_top10_holder_pct: float


def _c(name, status, detail, remedy=None, remediable=True):
    return {"check": name, "status": status, "detail": detail, "remedy": remedy, "remediable": remediable}


def ext_findings(exts) -> list:
    out = []
    for e in exts or []:
        name = e.get("extension")
        if name not in BAD_EXTENSIONS:
            continue
        st = e.get("state") or {}
        if name == "transferFeeConfig":
            bps = max(int((st.get("newerTransferFee") or {}).get("transferFeeBasisPoints", 0)),
                      int((st.get("olderTransferFee") or {}).get("transferFeeBasisPoints", 0)))
            if bps == 0:
                continue
            out.append(f"transfer fee {bps} bps")
        elif name == "transferHook" and not st.get("programId"):
            continue
        elif name == "defaultAccountState" and st.get("accountState") != "frozen":
            continue
        else:
            out.append(BAD_EXTENSIONS[name])
    return out


def challenge(inp: ChallengeInput, market, clock) -> dict:
    ev, th = inp.evidence, inp.thesis
    t = clock()  # quote freshness is judged at the moment the raw evidence is read
    checks = []
    mi = ev.get("mint_info") or {}
    pc = ev.get("pool_check") or {}
    q = ev.get("quotes") or {}
    m = ev.get("metrics") or {}
    if not mi.get("exists") or not mi.get("is_mint"):
        checks.append(_c("mint_verified", "fail", "mint account could not be verified on-chain",
                         "a successful on-chain mint lookup"))
    else:
        checks.append(_c("mint_verified", "pass", f"mint exists, decimals {mi.get('decimals')}"))
    checks.append(_c("token_program", "pass" if ev.get("token_program_known") else "fail",
                     f"program {ev.get('token_program')}", "mint owned by SPL Token or Token-2022"))
    sym = (ev.get("symbol") or "").upper()
    known = {k.upper(): v for k, v in inp.known_tickers.items()}
    if sym in known and known[sym] != ev["mint"]:
        checks.append(_c("copied_ticker", "fail", f"ticker {sym} belongs to mint {known[sym]}, this is {ev['mint']}",
                         None, remediable=False))
    else:
        checks.append(_c("copied_ticker", "pass", "ticker not in known list or mint matches"))
    if pc.get("found_in_second_source") and pc.get("quote_matches") and pc.get("base_matches"):
        checks.append(_c("pool_cross_check", "pass", f"pool confirmed by second source on {pc.get('venue')}"))
    else:
        checks.append(_c("pool_cross_check", "fail", "pool, quote or mint not confirmed by a second source",
                         "second source lists this pool with the same mint and quote asset"))
    age = (ev.get("data_age") or {}).get("pool_age_min")
    if age is None or age < inp.min_pool_age_minutes:
        checks.append(_c("pool_age", "fail", f"pool age {age} min < {inp.min_pool_age_minutes} min",
                         f"re-check once the pool is at least {inp.min_pool_age_minutes} min old"))
    else:
        checks.append(_c("pool_age", "pass", f"pool age {age} min"))
    lq = pc.get("liquidity_quote")
    if lq is None or lq < inp.min_quote_depth:
        checks.append(_c("quote_depth", "fail", f"quote-side liquidity {lq} < {inp.min_quote_depth}",
                         f"quote-side liquidity of at least {inp.min_quote_depth}"))
    else:
        checks.append(_c("quote_depth", "pass", f"quote-side liquidity {lq:.2f} (reported)"))
    ages = [t - x["fetched_at"] for x in (q.get("entry"), q.get("exit")) if x]
    if not ages:
        checks.append(_c("quote_fresh", "fail", "no executable quotes", "fresh entry and exit quotes"))
    elif max(ages) > inp.max_quote_age_seconds:
        checks.append(_c("quote_fresh", "fail", f"quote age {max(ages):.0f}s > {inp.max_quote_age_seconds}s (stale)",
                         f"entry and exit quotes newer than {inp.max_quote_age_seconds}s"))
    else:
        checks.append(_c("quote_fresh", "pass", f"quote age {max(ages):.1f}s"))
    if not th.get("exit_verified"):
        checks.append(_c("exit_route", "fail", "exit route coverage not established",
                         "a sell quote for the planned position size"))
    else:
        checks.append(_c("exit_route", "pass", f"exit route {q['exit'].get('route')}"))
    rt = m.get("round_trip_loss_pct")
    rep = pc.get("liquidity_usd")
    if rt is None or rt > inp.max_spread_pct:
        extra = f"; reported liquidity {rep:,.0f} USD" if rep else ""
        checks.append(_c("executable_depth", "fail",
                         f"round-trip loss at plan size {rt}% > {inp.max_spread_pct}% (thin executable depth{extra})",
                         f"round-trip loss at plan size below {inp.max_spread_pct}%"))
    else:
        checks.append(_c("executable_depth", "pass", f"round-trip loss {rt}% at plan size"))
    dv = m.get("price_divergence_pct")
    if dv is None:
        checks.append(_c("price_consistency", "fail", "could not compare route price with pool price",
                         "pool price from a second source plus a route quote"))
    elif dv > inp.max_price_divergence_pct:
        checks.append(_c("price_consistency", "fail", f"route vs pool price differ {dv}%",
                         f"prices agree within {inp.max_price_divergence_pct}%"))
    else:
        checks.append(_c("price_consistency", "pass", f"route vs pool price differ {dv}%"))
    pools = [p for p in ev.get("pairs") or [] if p.get("liquidity_usd")]
    if len(pools) > 1:
        tot = sum(p["liquidity_usd"] for p in pools)
        top = max(p["liquidity_usd"] for p in pools) / tot * 100
        checks.append(_c("liquidity_fragmentation", "info", f"{len(pools)} pools, largest holds {top:.0f}%"))
    if mi.get("is_mint"):
        if mi.get("mint_authority"):
            checks.append(_c("mint_authority", "fail", f"mint authority still set ({mi['mint_authority']})",
                             "mint authority revoked"))
        else:
            checks.append(_c("mint_authority", "pass", "mint authority revoked"))
        if mi.get("freeze_authority"):
            checks.append(_c("freeze_authority", "fail", f"freeze authority set ({mi['freeze_authority']})",
                             "freeze authority revoked"))
        else:
            checks.append(_c("freeze_authority", "pass", "freeze authority revoked"))
        bad = ext_findings(mi.get("extensions"))
        checks.append(_c("token_extensions", "fail" if bad else "pass",
                         ", ".join(bad) if bad else f"{len(mi.get('extensions') or [])} extensions, none restrictive",
                         None, remediable=not bad))
    holders_info = {"status": "unavailable", "top1_pct": None, "top5_pct": None, "top10_pct": None,
                    "excluded_pools": 0, "top_holders": []}
    try:
        holders = market.largest_accounts(ev["mint"])
        pool_addrs = {p["pool"] for p in ev.get("pairs") or []} | {ev["pool"]}
        supply = mi.get("supply") or 0
        if not supply:
            raise ValueError("supply unknown")
        excluded = [h for h in holders if h["owner"] in pool_addrs or h["owner"] in KNOWN_POOL_AUTHORITIES]
        rest = [h for h in holders if h not in excluded]
        top1 = (rest[0]["amount"] / supply * 100) if rest else 0.0
        top5 = sum(h["amount"] for h in rest[:5]) / supply * 100
        top10 = sum(h["amount"] for h in rest[:10]) / supply * 100
        holders_info = {
            "status": "ok",
            "top1_pct": round(top1, 2),
            "top5_pct": round(top5, 2),
            "top10_pct": round(top10, 2),
            "excluded_pools": len(excluded),
            "top_holders": [
                {"account_short": short(h.get("owner") or h["address"]),
                 "pct": round(h["amount"] / supply * 100, 2)}
                for h in rest[:10]
            ],
        }
        detail = (f"top holder {top1:.1f}%, top10 {top10:.1f}% of supply after excluding "
                  f"{len(excluded)} identified pool accounts (other wallet links are hypotheses)")
        ok = top1 <= inp.max_top_holder_pct and top10 <= inp.max_top10_holder_pct
        checks.append(_c("holder_concentration", "pass" if ok else "fail", detail,
                         None if ok else f"top holder <= {inp.max_top_holder_pct}% and top10 <= {inp.max_top10_holder_pct}%"))
    except (HttpError, ValueError, KeyError, PermissionError) as e:
        is_429 = (getattr(e, "status", None) == 429) or ("429" in str(e))
        holders_info["status"] = "rate_limited" if is_429 else "unavailable"
        checks.append(_c("holder_concentration", "fail", f"could not establish holder concentration ({e})",
                         "a successful largest-holder lookup"))
    fails = [c for c in checks if c["status"] == "fail"]
    return {"plan_id": inp.plan_id, "version": inp.version, "checked_at": t,
            "veto": bool(fails), "checks": checks, "holders": holders_info,
            "veto_reasons": [f"{c['check']}: {c['detail']}" for c in fails],
            "resolve_by": [f"{c['check']}: {c['remedy']}" for c in fails if c["remediable"] and c["remedy"]],
            "remediable": all(c["remediable"] for c in fails) if fails else None}
