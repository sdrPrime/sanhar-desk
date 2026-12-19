#!/usr/bin/env python3
"""Build docs/snapshot.json and docs/ledger.json for the static web terminal.

Read-only with respect to trading: it runs `./desk status` / `./desk candidates` (read commands),
reads data/journal.jsonl and config.toml, and writes docs/snapshot.json and docs/ledger.json.
It never signs or submits, and never leaks RPC API keys or query parameters.

Usage (from the repo root):
  python3 scripts/build_snapshot.py            # build snapshot.json and update ledger.json
  python3 scripts/build_snapshot.py --backfill # backfill ledger.json from all historical snapshot commits
"""
import argparse, json, os, re, subprocess, sys, time, tomllib
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sanhar_desk.config import resolve_rpc_url, DEFAULT_PUBLIC_RPC_URL
from sanhar_desk.ledger import (
    MAX_LEDGER_ENTRIES,
    build_ledger_doc,
    extract_entries_from_snapshot,
    merge_ledger_entries,
)
from sanhar_desk.util import redact_secret_text, redact_url

ET = ZoneInfo("America/New_York")
TERMINAL = {"VETOED", "REJECTED", "EXPIRED", "CONFIRMED"}
ROLES = {"spotter": "Spotter", "researcher": "Researcher", "challenger": "Challenger",
         "risk_manager": "Risk Manager", "order_operator": "Order Operator", "recorder": "Recorder",
         "coordinator": "Coordinator"}
B58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def et(ts, fmt="%b %d %H:%M:%S"):
    return datetime.fromtimestamp(ts, ET).strftime(fmt) if ts else None


def iso_utc(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else None


def clean(s):
    s = redact_secret_text(str(s or ""))
    s = re.sub(r"could not establish holder concentration \(HTTP 429.*?\}\s*\)",
               "holder lookup failed (public RPC rate-limited, HTTP 429)", s, flags=re.S)
    s = re.sub(r"\(HTTP (\d+) from ([\w.-]+) \{.*?\}\)", r"(HTTP \1 from \2)", s, flags=re.S)
    s = re.sub(r"\d+\.\d{3,}", lambda m: ("%.2f" % float(m.group(0))).rstrip("0").rstrip("."), s)
    return s.strip()[:400]


def cli(*args):
    return subprocess.run(["./desk", *args], cwd=ROOT, capture_output=True, text=True).stdout


HISTORY_KEEP = 48  # small rolling summary of recent refreshes, kept inside docs/snapshot.json


def rolling_history(now, snap_et, n_signals, n_tokens, states):
    """Previous snapshot's history (newest first) plus this run, capped at HISTORY_KEEP entries."""
    prev = []
    try:
        old = json.load(open(os.path.join(ROOT, "docs", "snapshot.json")))
        prev = old.get("history") or [dict(generated_at=old.get("generated_at"), snapshot_et=old.get("snapshot_et"),
                                            signals=len(old.get("signals") or []), researched=len(old.get("tokens") or []),
                                            states=old.get("states") or {})]
    except (OSError, ValueError):
        prev = []
    cur = dict(generated_at=round(now), snapshot_et=snap_et, signals=n_signals, researched=n_tokens, states=states)
    return ([cur] + [h for h in prev if isinstance(h, dict)])[:HISTORY_KEEP]


def _extract_holders(ch, hold_checks):
    h = ch.get("holders")
    if isinstance(h, dict) and h.get("status"):
        return h
    if hold_checks:
        c = hold_checks[0]
        if c.get("status") == "fail" and "429" in str(c.get("detail") or ""):
            return {"status": "rate_limited", "top1_pct": None, "top5_pct": None, "top10_pct": None,
                    "excluded_pools": 0, "top_holders": []}
        m1 = re.search(r"top holder ([\d.]+)%, top10 ([\d.]+)%", str(c.get("detail") or ""))
        if m1:
            return {"status": "ok", "top1_pct": float(m1.group(1)), "top5_pct": None,
                    "top10_pct": float(m1.group(2)), "excluded_pools": 0, "top_holders": []}
    return {"status": "unavailable", "top1_pct": None, "top5_pct": None, "top10_pct": None,
            "excluded_pools": 0, "top_holders": []}


def _load_existing_ledger(ledger_path):
    try:
        doc = json.load(open(ledger_path))
        if isinstance(doc, dict) and isinstance(doc.get("entries"), list):
            return doc["entries"]
    except (OSError, ValueError):
        pass
    return []


def write_ledger(entries, now_ts, ledger_path):
    os.makedirs(os.path.dirname(ledger_path), exist_ok=True)
    doc = build_ledger_doc(entries, now_ts, max_entries=MAX_LEDGER_ENTRIES)
    with open(ledger_path, "w") as f:
        json.dump(doc, f, separators=(",", ":"), ensure_ascii=False)
    return doc


def backfill_ledger_from_git(ledger_path):
    """Extract reviewed tokens from all historical git commits touching docs/snapshot.json."""
    commits = subprocess.check_output(
        ["git", "log", "--reverse", "--format=%H", "--", "docs/snapshot.json"],
        cwd=ROOT, text=True,
    ).strip().splitlines()
    entries = _load_existing_ledger(ledger_path)
    seen_commits = 0
    for h in commits:
        raw = subprocess.check_output(["git", "show", f"{h}:docs/snapshot.json"], cwd=ROOT, text=True)
        snap = json.loads(raw)
        incoming = extract_entries_from_snapshot(snap)
        entries = merge_ledger_entries(entries, incoming, max_entries=MAX_LEDGER_ENTRIES)
        seen_commits += 1
    doc = write_ledger(entries, time.time(), ledger_path)
    print(f"backfilled {ledger_path} from {seen_commits} snapshot commits: {doc['total_entries']} unique entries")
    return 0


def build_snapshot():
    status = cli("status")
    cfg_path = os.path.join(ROOT, "config.toml")
    if not os.path.exists(cfg_path):
        cfg_path = os.path.join(ROOT, "config.example.toml")
    cfg = tomllib.load(open(cfg_path, "rb"))
    rpc_url = resolve_rpc_url(cfg.get("desk", {}).get("rpc_url"))
    rpc_is_custom = redact_url(rpc_url) != redact_url(DEFAULT_PUBLIC_RPC_URL)

    ev = [json.loads(l) for l in open(os.path.join(ROOT, "data", "journal.jsonl")) if l.strip()]
    now = time.time()

    feeds = {"GeckoTerminal (new pools)": 0, "DexScreener (pair check)": 0,
             "Jupiter (quotes)": 0, "Solana RPC (mint/holders)": 0}
    signals, timeline, last, planned = {}, [], {}, set()
    for e in ev:
        role = ROLES.get(e.get("role"), e.get("role"))
        if e["type"] == "signal.new":
            s = e["data"]["signal"]
            signals[s["signal_id"]] = s
            timeline.append(dict(ts=e["ts"], seq=e["seq"], t=et(e["ts"]), role=role, kind="signal.new",
                                 plan=None, sym=s.get("symbol"),
                                 text=f"{s['signal_id']} {s['kind']} {s['venue']}, {s['change'].get('age_minutes')} min old, reserve {round(s['change'].get('reserve_usd') or 0):,} USD"))
        elif e["type"] == "market.observation":
            feeds["GeckoTerminal (new pools)"] = max(feeds["GeckoTerminal (new pools)"], e["data"]["observation"].get("fetched_at") or 0)
        elif e["type"] == "plan.update":
            p = e["data"]["plan"]
            last[e["plan_id"]] = e
            planned.add(p["signal"]["signal_id"])
            why = clean(e["reason"] if e["role"] != "challenger" else (p.get("review_note") or e["reason"]))
            timeline.append(dict(ts=e["ts"], seq=e["seq"], t=et(e["ts"]), role=role, kind="plan.update",
                                 plan=e["plan_id"], sym=p["instrument"].get("symbol"),
                                 text=f"{e['plan_id']} {e['before'] or 'new'} -> {e['after']}. {why}"))
            evd = p.get("evidence") or {}
            for pr in evd.get("pairs") or []:
                feeds["DexScreener (pair check)"] = max(feeds["DexScreener (pair check)"], pr.get("fetched_at") or 0)
            for k in ("entry", "exit", "reference"):
                q = (evd.get("quotes") or {}).get(k)
                if isinstance(q, dict):
                    feeds["Jupiter (quotes)"] = max(feeds["Jupiter (quotes)"], q.get("fetched_at") or 0)
            mi = evd.get("mint_info") or {}
            if mi.get("fetched_at"):
                feeds["Solana RPC (mint/holders)"] = max(feeds["Solana RPC (mint/holders)"], mi["fetched_at"])

    sig_rows = []
    for s in sorted(signals.values(), key=lambda s: -s["observed_at"]):
        pool = s.get("pool") or ""
        sig_rows.append(dict(id=s["signal_id"], t=et(s["observed_at"]), sym=s.get("symbol"), mint=s["mint"],
                             pool=pool if B58.match(pool) else None, venue=s.get("venue"), kind=s["kind"],
                             age=s["change"].get("age_minutes"), reserve=s["change"].get("reserve_usd"),
                             researched=s["signal_id"] in planned))

    tokens, plans, reviews = [], [], {}
    for pid, e in last.items():
        p = e["data"]["plan"]
        ins, evd, ch = p["instrument"], p.get("evidence") or {}, p.get("challenge") or {}
        checks = ch.get("checks") or []
        hold = [c for c in checks if c["check"] == "holder_concentration"]
        holders_info = _extract_holders(ch, hold)
        obs = evd.get("observation") or {}
        pairs = evd.get("pairs") or []
        dq = [x.get("liquidity_quote") for x in pairs if x.get("liquidity_quote") is not None]
        metrics = evd.get("metrics") or {}
        decision_price_sol = metrics.get("route_price_quote_per_token")
        if decision_price_sol is None:
            decision_price_sol = (evd.get("pool_check") or {}).get("price_native") or obs.get("price_in_quote")
        decision_price_usd = obs.get("token_price_usd")
        if decision_price_usd is None and pairs:
            decision_price_usd = pairs[0].get("price_usd")

        if p["state"] == "VETOED":
            reasons = [c["check"] + ": " + clean(c["detail"]) for c in checks if c["status"] == "fail"]
        else:
            reasons = [clean(p.get("review_note"))]
        pool = ins.get("pool") or ""
        base = dict(plan=pid, sym=ins.get("symbol"), mint=ins["mint"], pool=pool if B58.match(pool) else None,
                    venue=ins.get("venue"), state=p["state"], ver=p["version"], upd_ts=p["updated_at"], upd=et(p["updated_at"]),
                    decision_time=iso_utc(p["updated_at"]))
        tokens.append(dict(base, age=(evd.get("data_age") or {}).get("pool_age_min"), res=obs.get("reserve_usd"),
                           dq=max(dq) if dq else None, gap=metrics.get("price_divergence_pct"),
                           decision_price_sol=decision_price_sol, decision_price_usd=decision_price_usd,
                           holder=("fail · RPC 429" if holders_info["status"] == "rate_limited"
                                   else (hold[0]["status"] if hold else "not run")),
                           holders=holders_info,
                           reasons=reasons, npass=sum(c["status"] == "pass" for c in checks), nchk=len(checks)))
        rk = p.get("risk") or {}
        pv = p.get("preview") or {}
        plans.append(dict(base, expires=et(p.get("expires_at")),
                          size=(f"{rk['final_size']} {cfg['operator'].get('quote_asset_symbol', 'SOL')}" if rk.get("final_size") else None),
                          preview=(pv.get("text") if pv else None),
                          preview_status=pv.get("status"), note=clean(p.get("review_note"))))
        th = p.get("thesis") or {}
        reviews[pid] = dict(
            base, expires=et(p.get("expires_at")), created=et(p.get("created_at")),
            signal=f"{p['signal']['signal_id']} {p['signal']['kind']} from {p['signal'].get('source')}",
            thesis=clean(th.get("reason")) if th else None,
            invalidation=clean(th.get("invalidation")) if th else None,
            exit_verified=th.get("exit_verified") if th else None,
            exit_plan=([f"stop below {th['exit_plan'].get('stop_value_quote')} SOL", f"target {th['exit_plan'].get('target_value_quote')} SOL",
                        f"time stop {et(th['exit_plan'].get('time_stop'))} ET"] if th.get("exit_plan") else None),
            metrics=metrics,
            decision_price_sol=decision_price_sol,
            decision_price_usd=decision_price_usd,
            holders=holders_info,
            checks=[dict(check=c["check"], status=c["status"], detail=clean(c["detail"]), remedy=c.get("remedy") if c["status"] != "pass" else None) for c in checks],
            resolve_by=[clean(x) for x in ch.get("resolve_by") or []],
            risk=(dict(decision=rk.get("decision"), final_size=rk.get("final_size"), cap=rk.get("cap"), caps=rk.get("caps")) if rk else None),
            preview=pv.get("text") if pv else None,
            note=clean(p.get("review_note")),
            history=[dict(t=x["t"], role=x["role"], text=x["text"]) for x in timeline if x["plan"] == pid])

    tokens.sort(key=lambda x: -x["upd_ts"]); plans.sort(key=lambda x: -x["upd_ts"])
    timeline.sort(key=lambda x: -x["seq"])
    for x in tokens + plans:
        x.pop("upd_ts", None)

    pend = [r for r in sig_rows if not r["researched"]]
    conf = cfg.get("placeholders", {}).get("confirmed_by_operator", [])
    m = re.search(r"placeholders in use: (.*)", status)
    names = m.group(1).split(", ") if m else list(cfg["operator"].keys())
    settings = [dict(key=k, value=json.dumps(cfg["operator"].get(k)), confirmed=k in conf) for k in names]
    g = lambda r: (re.search(r, status) or [None, None])[1]
    states = {}
    for x in plans:
        states[x["state"]] = states.get(x["state"], 0) + 1
    role_counts = {r: 0 for r in ["Spotter", "Researcher", "Challenger", "Risk Manager", "Order Operator", "Recorder"]}
    for x in timeline:
        role_counts[x["role"]] = role_counts.get(x["role"], 0) + 1

    out = dict(
        generated_at=now,
        snapshot_et=et(now, "%b %d, %Y %H:%M:%S") + " ET",
        release="Release 1 - watch-only",
        execution="LOCKED",
        rpc_provider="custom" if rpc_is_custom else "public",
        desk_state=g(r"desk: (\w+)"),
        paused=bool(re.search(r"desk: paused", status, re.I)),
        events=len(ev), chain_ok="chain ok=True" in status,
        journal_last_write_et=et(max(e["ts"] for e in ev)) + " ET" if ev else None,
        open_plans=g(r"open plans (\d+/\d+)"), exposure=g(r"open exposure ([\d.]+ SOL)"),
        loss=g(r"realized loss today ([\d.]+ SOL)"),
        confirmed=len(conf), total=len(settings),
        feed_max_age_seconds=cfg.get("desk", {}).get("feed_max_age_seconds", 120),
        feeds=[dict(name=k, last_et=(et(v) + " ET") if v else "no data yet",
                    age_s=round(now - v) if v else None) for k, v in feeds.items()],
        states=states, role_counts=role_counts,
        signals=sig_rows,
        pending_count=len(pend), pending=[r["id"] for r in pend],
        tokens=tokens, plans=plans, reviews=reviews,
        candidates=dict(active=[x["plan"] for x in plans if x["state"] not in TERMINAL],
                        recent_closed=[x["plan"] for x in plans if x["state"] in TERMINAL][:5]),
        timeline=[{k: v for k, v in x.items() if k != "ts"} for x in timeline],
        settings=settings,
        run_scope=os.environ.get("SANHAR_SNAPSHOT_SCOPE") or None,
        history=rolling_history(now, et(now, "%b %d, %Y %H:%M:%S") + " ET", len(sig_rows), len(tokens), states),
    )
    os.makedirs(os.path.join(ROOT, "docs"), exist_ok=True)
    path = os.path.join(ROOT, "docs", "snapshot.json")
    json.dump(out, open(path, "w"), separators=(",", ":"), ensure_ascii=False)

    ledger_path = os.path.join(ROOT, "docs", "ledger.json")
    existing = _load_existing_ledger(ledger_path)
    merged = merge_ledger_entries(existing, extract_entries_from_snapshot(out), max_entries=MAX_LEDGER_ENTRIES)
    ledger_doc = write_ledger(merged, now, ledger_path)

    print(f"wrote {path}: snapshot {out['snapshot_et']}, {len(sig_rows)} signals, {len(tokens)} researched, "
          f"{len(plans)} plans, {len(timeline)} timeline rows; ledger={ledger_doc['total_entries']} entries")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build docs/snapshot.json and docs/ledger.json")
    ap.add_argument("--backfill", action="store_true", help="Backfill docs/ledger.json from git snapshot history")
    args = ap.parse_args(argv)
    if args.backfill:
        return backfill_ledger_from_git(os.path.join(ROOT, "docs", "ledger.json"))
    return build_snapshot()


if __name__ == "__main__":
    sys.exit(main())
