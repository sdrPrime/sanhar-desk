"""Rolling ledger for reviewed tokens (used by the watch-only Veto Scorecard).

Pure, stdlib-only helpers to extract, deduplicate, flag price outliers, and bound
the rolling history in docs/ledger.json.
"""
from __future__ import annotations
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
MAX_LEDGER_ENTRIES = 750
OUTLIER_PRICE_SOL_MAX = 5.0
TERMINAL_STATES = frozenset({"VETOED", "REJECTED", "EXPIRED", "CONFIRMED"})


def is_price_outlier(price_sol: float | None, price_usd: float | None = None) -> bool:
    """Flag obviously corrupted decision-time quotes (e.g., > 5 SOL per meme token or <= 0)."""
    if price_sol is not None:
        try:
            v = float(price_sol)
            if v <= 0 or v > OUTLIER_PRICE_SOL_MAX:
                return True
        except (TypeError, ValueError):
            return True
    if price_usd is not None:
        try:
            u = float(price_usd)
            if u <= 0 or u > 1000.0:
                return True
        except (TypeError, ValueError):
            return True
    return False


def _et_to_iso_utc(et_str: str | None, fallback_ts: float | None = None) -> str | None:
    """Convert a snapshot ET timestamp like 'Dec 16 12:09:56' or 'Dec 16, 2026 12:15:15 ET' to ISO UTC."""
    if et_str:
        s = str(et_str).strip()
        if s.endswith(" ET"):
            s = s[:-3].strip()
        try:
            datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")
            return s
        except ValueError:
            pass
        try:
            dt = datetime.strptime(s, "%b %d, %Y %H:%M:%S").replace(tzinfo=ET)
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            pass
        # Short format without year, e.g. 'Dec 16 12:09:56' — infer year from fallback_ts
        try:
            year = datetime.fromtimestamp(fallback_ts, ET).year if fallback_ts else datetime.now(ET).year
            dt = datetime.strptime(f"{s} {year}", "%b %d %H:%M:%S %Y").replace(tzinfo=ET)
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            pass
    if fallback_ts is not None:
        return datetime.fromtimestamp(float(fallback_ts), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return None


def _veto_codes(reasons: list[str] | None, state: str | None) -> list[str]:
    if state != "VETOED" or not reasons:
        return []
    codes = []
    for r in reasons:
        head = str(r or "").split(":", 1)[0].strip()
        if head and head not in codes:
            codes.append(head)
    return codes


def extract_entries_from_snapshot(snap: dict) -> list[dict]:
    """Extract normalized ledger entries from a docs/snapshot.json dict."""
    gen_at = snap.get("generated_at")
    snap_time = _et_to_iso_utc(snap.get("snapshot_et"), gen_at)
    reviews = snap.get("reviews") or {}
    out = []
    for t in snap.get("tokens") or []:
        mint = t.get("mint")
        plan_id = t.get("plan")
        if not mint or not plan_id:
            continue
        rev = reviews.get(plan_id) or {}
        metrics = rev.get("metrics") or {}
        price_sol = t.get("decision_price_sol")
        if price_sol is None:
            price_sol = metrics.get("route_price_quote_per_token")
        price_usd = t.get("decision_price_usd")
        reasons = [str(x) for x in (t.get("reasons") or []) if x]
        state = t.get("state") or "UNKNOWN"
        dec_time = t.get("decision_time") or _et_to_iso_utc(t.get("upd"), gen_at) or snap_time
        entry = {
            "mint": mint,
            "pool": t.get("pool"),
            "sym": t.get("sym") or "?",
            "venue": t.get("venue"),
            "plan_id": plan_id,
            "verdict": state,
            "state": state,
            "veto_reasons": reasons if state == "VETOED" else [],
            "veto_codes": _veto_codes(reasons, state),
            "decision_price_sol": price_sol,
            "decision_price_usd": price_usd,
            "decision_liquidity_usd": t.get("res"),
            "decision_time": dec_time,
            "snapshot_time": snap_time,
            "price_outlier": is_price_outlier(price_sol, price_usd),
            "npass": t.get("npass"),
            "nchk": t.get("nchk"),
        }
        out.append(entry)
    return out


def merge_ledger_entries(existing: list[dict], incoming: list[dict], max_entries: int = MAX_LEDGER_ENTRIES) -> list[dict]:
    """Deduplicate by (mint, plan_id), upgrading non-terminal -> terminal states, and bound size."""
    by_key: dict[tuple[str, str], dict] = {}
    for e in existing or []:
        if not isinstance(e, dict) or not e.get("mint") or not e.get("plan_id"):
            continue
        k = (e["mint"], e["plan_id"])
        by_key[k] = dict(e)

    for e in incoming or []:
        if not isinstance(e, dict) or not e.get("mint") or not e.get("plan_id"):
            continue
        k = (e["mint"], e["plan_id"])
        prev = by_key.get(k)
        if prev is None:
            by_key[k] = dict(e)
            continue
        # Preserve earliest decision_time; upgrade state/reasons/prices if newer or moving to terminal
        merged = dict(prev)
        prev_term = prev.get("state") in TERMINAL_STATES
        new_term = e.get("state") in TERMINAL_STATES
        if new_term or not prev_term:
            merged.update({kk: vv for kk, vv in e.items() if vv is not None})
            if e.get("veto_reasons"):
                merged["veto_reasons"] = e["veto_reasons"]
                merged["veto_codes"] = e.get("veto_codes") or _veto_codes(e["veto_reasons"], merged.get("state"))
        # Keep earliest non-null decision_time
        times = [x for x in (prev.get("decision_time"), e.get("decision_time")) if x]
        if times:
            merged["decision_time"] = min(times)
        # Recompute price_outlier defensively
        merged["price_outlier"] = is_price_outlier(merged.get("decision_price_sol"), merged.get("decision_price_usd"))
        by_key[k] = merged

    entries = list(by_key.values())
    entries.sort(key=lambda x: (x.get("decision_time") or x.get("snapshot_time") or "", x.get("plan_id") or ""), reverse=True)
    return entries[:max(1, int(max_entries))]


def build_ledger_doc(entries: list[dict], updated_at: float, max_entries: int = MAX_LEDGER_ENTRIES) -> dict:
    bounded = entries[:max(1, int(max_entries))]
    return {
        "schema_version": 1,
        "updated_at": round(float(updated_at), 3),
        "updated_et": datetime.fromtimestamp(float(updated_at), ET).strftime("%b %d, %Y %H:%M:%S") + " ET",
        "max_entries": int(max_entries),
        "total_entries": len(bounded),
        "entries": bounded,
    }
