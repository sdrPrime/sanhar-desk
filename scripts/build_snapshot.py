#!/usr/bin/env python3
"""Build docs/snapshot.json for the static web terminal from the desk journal + CLI output.

Read-only with respect to trading: it runs `./desk status` / `./desk candidates` (read commands),
reads data/journal.jsonl and config.toml, and writes docs/snapshot.json. It never signs or submits.

Usage (from the repo root):  python3 scripts/build_snapshot.py
"""
import json, os, re, subprocess, sys, time, tomllib
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ET = ZoneInfo("America/New_York")
TERMINAL = {"VETOED", "REJECTED", "EXPIRED", "CONFIRMED"}
ROLES = {"spotter": "Spotter", "researcher": "Researcher", "challenger": "Challenger",
         "risk_manager": "Risk Manager", "order_operator": "Order Operator", "recorder": "Recorder",
         "coordinator": "Coordinator"}
B58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def et(ts, fmt="%b %d %H:%M:%S"):
    return datetime.fromtimestamp(ts, ET).strftime(fmt) if ts else None


def clean(s):
    s = str(s or "")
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


def main():
    status = cli("status")
    cfg_path = os.path.join(ROOT, "config.toml")
    if not os.path.exists(cfg_path):
        cfg_path = os.path.join(ROOT, "config.example.toml")
    cfg = tomllib.load(open(cfg_path, "rb"))
    ev = [json.loads(l) for l in open(os.path.join(ROOT, "data", "journal.jsonl")) if l.strip()]
    now = time.time()

    feeds = {"GeckoTerminal (new pools)": 0, "DexScreener (pair check)": 0,
             "Jupiter lite (quotes)": 0, "Solana RPC (mint/holders)": 0}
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
                    feeds["Jupiter lite (quotes)"] = max(feeds["Jupiter lite (quotes)"], q.get("fetched_at") or 0)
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
        obs = evd.get("observation") or {}
        dq = [x.get("liquidity_quote") for x in evd.get("pairs") or [] if x.get("liquidity_quote") is not None]
        if p["state"] == "VETOED":
            reasons = [c["check"] + ": " + clean(c["detail"]) for c in checks if c["status"] == "fail"]
        else:
            reasons = [clean(p.get("review_note"))]
        pool = ins.get("pool") or ""
        base = dict(plan=pid, sym=ins.get("symbol"), mint=ins["mint"], pool=pool if B58.match(pool) else None,
                    venue=ins.get("venue"), state=p["state"], ver=p["version"], upd_ts=p["updated_at"], upd=et(p["updated_at"]))
        tokens.append(dict(base, age=(evd.get("data_age") or {}).get("pool_age_min"), res=obs.get("reserve_usd"),
                           dq=max(dq) if dq else None, gap=(evd.get("metrics") or {}).get("price_divergence_pct"),
                           holder=("fail · RPC 429" if hold and hold[0]["status"] == "fail" and "429" in hold[0]["detail"]
                                   else (hold[0]["status"] if hold else "not run")),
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
            metrics=evd.get("metrics") or {},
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
    print(f"wrote {path}: snapshot {out['snapshot_et']}, {len(sig_rows)} signals, {len(tokens)} researched, "
          f"{len(plans)} plans, {len(timeline)} timeline rows")


if __name__ == "__main__":
    sys.exit(main())
