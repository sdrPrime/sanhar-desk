"""SPOTTER: discovers candidates from pool observations. Cannot size, approve or submit."""
from __future__ import annotations
import math
from dataclasses import dataclass

from ..util import sha, short

NEW_POOL_WINDOW_MIN = 24 * 60
LIQ_CHANGE_PCT = 25.0
SPIKE_RATIO = 3.0
MIN_SPIKE_VOLUME_USD = 1000.0
MIN_SPIKE_SWAPS = 20


@dataclass(frozen=True)
class SpotterInput:
    observations: list
    baselines: dict          # pool -> last observation seen
    seen_signal_ids: frozenset
    pool_allowlist: tuple
    now: float


def _signal(o: dict, kind: str, event_key: str, change: dict, baseline: str) -> dict:
    sid = "S-" + sha(o["chain"], o["pool"], kind, event_key)[:16]
    vol = (o.get("volume_usd") or {}).get("h1") or 0
    pri = math.log10(1 + (o.get("reserve_usd") or 0)) + math.log10(1 + vol)
    return {"signal_id": sid, "kind": kind, "event_key": event_key, "chain": o["chain"],
            "mint": o["mint"], "pool": o["pool"], "venue": o.get("venue"), "symbol": o.get("symbol"),
            "quote_mint": o["quote_mint"], "source": o["source"], "observed_at": o["fetched_at"],
            "change": change, "baseline": baseline, "priority": round(pri, 3)}


def _swaps(t: dict | None) -> int:
    t = t or {}
    return int(t.get("buys", 0)) + int(t.get("sells", 0))


def detect(inp: SpotterInput) -> tuple[list[dict], list[dict]]:
    new, dupes, batch = [], [], set()
    for o in inp.observations:
        if not o.get("pool") or not o.get("mint"):
            continue
        if inp.pool_allowlist and o["pool"] not in inp.pool_allowlist:
            continue
        age_min = (inp.now - o["pool_created_at"]) / 60 if o.get("pool_created_at") else None
        base = inp.baselines.get(o["pool"])
        cands = []
        young = age_min is not None and age_min < 60
        if age_min is not None and age_min <= NEW_POOL_WINDOW_MIN:  # repeats removed by signal-id dedupe
            cands.append(_signal(o, "NEW_POOL", str(int(o["pool_created_at"])),
                                 {"metric": "pool_created", "age_minutes": round(age_min, 1),
                                  "reserve_usd": o.get("reserve_usd")},
                                 "unavailable (new pool)" if base is None else "previous observation exists"))
        bucket = str(int(o["fetched_at"] // 300))
        if base is not None and base.get("reserve_usd") and o.get("reserve_usd"):
            d = (o["reserve_usd"] - base["reserve_usd"]) / base["reserve_usd"] * 100
            if abs(d) >= LIQ_CHANGE_PCT:
                cands.append(_signal(o, "LIQUIDITY_CHANGE", bucket,
                                     {"metric": "reserve_usd", "before": base["reserve_usd"],
                                      "after": o["reserve_usd"], "change_pct": round(d, 1)},
                                     "previous observation of this pool"))
        vol = o.get("volume_usd") or {}
        tx = o.get("txns") or {}
        if young:
            label = "unavailable (pool younger than 1h)"
        else:
            label = "h1 average from source"
            m5, h1 = vol.get("m5") or 0, vol.get("h1") or 0
            if h1 > 0 and m5 >= MIN_SPIKE_VOLUME_USD and m5 / (h1 / 12) >= SPIKE_RATIO:
                cands.append(_signal(o, "VOLUME_SPIKE", bucket,
                                     {"metric": "volume_usd_m5", "before": round(h1 / 12, 2),
                                      "after": m5, "ratio": round(m5 / (h1 / 12), 2)}, label))
            s5, s60 = _swaps(tx.get("m5")), _swaps(tx.get("h1"))
            if s60 > 0 and s5 >= MIN_SPIKE_SWAPS and (s5 / 5) / (s60 / 60) >= SPIKE_RATIO:
                cands.append(_signal(o, "SWAP_RATE_SPIKE", bucket,
                                     {"metric": "swaps_per_min", "before": round(s60 / 60, 2),
                                      "after": round(s5 / 5, 2), "ratio": round((s5 / 5) / (s60 / 60), 2)}, label))
        for s in cands:
            s["baseline_status"] = label if s["kind"] != "NEW_POOL" else s["baseline"]
            if s["signal_id"] in inp.seen_signal_ids or s["signal_id"] in batch:
                dupes.append(s)
            else:
                batch.add(s["signal_id"])
                new.append(s)
    new.sort(key=lambda s: -s["priority"])
    return new, dupes


def describe(s: dict) -> str:
    c = s["change"]
    if s["kind"] == "NEW_POOL":
        return f"new pool {short(s['pool'])}, {c.get('age_minutes')} min old, reserve {c.get('reserve_usd') or 0:,.0f} USD"
    if s["kind"] == "LIQUIDITY_CHANGE":
        return f"liquidity {c['change_pct']:+}% ({c['before']:,.0f} -> {c['after']:,.0f} USD)"
    return f"{c['metric']} {c['before']} -> {c['after']} (x{c['ratio']})"
