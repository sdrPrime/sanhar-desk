"""RECORDER: owns reporting from the journal. Can report status; cannot advance an order."""
from __future__ import annotations
from collections import Counter

from ..state import TERMINAL, State
from ..util import iso, short


def status(desk) -> str:
    cfg, now = desk.cfg, desk.clock()
    jh = desk.journal.health()
    ex = desk.execution.status()
    st = Counter(p["state"] for p in desk.plans.values())
    lines = ["STATUS  (all times UTC)", f"  now: {iso(now)}",
             f"  execution: LOCKED ({ex['reason']})",
             f"  desk: {'PAUSED - ' + str(desk.pause_reason) if desk.paused else 'running (watch-only)'}"]
    if desk.halted_reason:
        lines.append(f"  HALTED: {desk.halted_reason}")
    lines.append(f"  journal: {'healthy' if jh['ok'] else 'UNHEALTHY'}, {jh['events']} events, chain ok={jh['chain_ok']}, "
                 f"last write {iso(jh['last_write'])}" + (f", error: {jh['error']}" if jh["error"] else ""))
    if desk.feed_times:
        for src, t in sorted(desk.feed_times.items()):
            age = now - t
            flag = "fresh" if age <= cfg.feed_max_age_seconds else "STALE"
            lines.append(f"  feed {src}: last data {age:.0f}s ago ({flag}, limit {cfg.feed_max_age_seconds:.0f}s)")
    else:
        lines.append("  feeds: no observations yet")
    qt = [p["risk"]["quotes"]["entry"]["fetched_at"] for p in desk.plans.values()
          if (p.get("risk") or {}).get("quotes", {}).get("entry")]
    lines.append(f"  latest sized quote age: {now - max(qt):.0f}s" if qt else "  latest sized quote age: n/a")
    lines.append(f"  unresolved signatures: {ex['unresolved_signatures']}   pending operator actions: {ex['pending_operator_actions']}")
    lines.append("  plans: " + (", ".join(f"{k} {v}" for k, v in sorted(st.items())) or "none"))
    lines.append(f"  open plans {len(desk.open_plans())}/{cfg.max_open_plans}   open exposure 0 {cfg.quote_asset_symbol}   "
                 f"realized loss today {desk.realized_loss_today()} {cfg.quote_asset_symbol} (resets 00:00 UTC)")
    ph = cfg.placeholders
    lines.append(f"  operator settings: {14 - len(ph)}/14 confirmed; placeholders in use: {', '.join(ph) if ph else 'none'}")
    if desk.last_cycle:
        c = desk.last_cycle
        lines.append(f"  last cycle: {c['observations']} observations, {c['new_signals']} new signals, "
                     f"{c['duplicates']} duplicates, {len(c['researched'])} researched, errors: {c['errors'] or 'none'}")
    if desk.paused:
        lines.append("  to resume: fix the cause, then run './desk resume'")
    return "\n".join(lines)


def _row(p: dict, sym: str) -> str:
    i = p["instrument"]
    rk = p.get("risk") or {}
    size = f"{rk['final_size']} {sym}" if rk.get("final_size") else "-"
    return (f"  {p['plan_id']} v{p['version']}  {p['state']:<9} {str(i.get('symbol'))[:12]:<12} mint {short(i['mint'])} "
            f"pool {short(i['pool'])} {str(i.get('venue'))[:12]:<12} size {size}\n      {p.get('review_note')}")


def candidates(desk, include_recent_terminal: int = 5) -> str:
    sym = desk.cfg.quote_asset_symbol
    act = [p for p in desk.plans.values() if State(p["state"]) not in TERMINAL]
    done = sorted([p for p in desk.plans.values() if State(p["state"]) in TERMINAL],
                  key=lambda p: -p["updated_at"])[:include_recent_terminal]
    out = ["CANDIDATES", " active:"] + ([_row(p, sym) for p in sorted(act, key=lambda p: -p["updated_at"])] or ["  none"])
    out += [" recently closed (vetoed / rejected / expired are kept in history):"] + ([_row(p, sym) for p in done] or ["  none"])
    planned = {p["signal"]["signal_id"] for p in desk.plans.values()}
    pend = [s for s in desk.signals.values() if s["signal_id"] not in planned]
    pend.sort(key=lambda s: -s["observed_at"])
    out.append(f" signals not yet researched: {len(pend)} (showing up to 5)")
    from .spotter import describe
    for s in pend[:5]:
        out.append(f"  {s['signal_id']} {s['kind']:<15} {str(s.get('symbol'))[:12]:<12} mint {short(s['mint'])}  {describe(s)}  [baseline: {s.get('baseline_status')}]")
    return "\n".join(out)


def review(desk, plan_id: str) -> str:
    p = desk.plans.get(plan_id) or next((x for x in desk.plans.values() if x["plan_id"].startswith(plan_id)), None)
    if not p:
        return f"no plan {plan_id}"
    i, out = p["instrument"], []
    out.append(f"REVIEW {p['plan_id']} v{p['version']}  state {p['state']}")
    out.append(f"  token {i.get('symbol')} (display label only)  mint {i['mint']}")
    out.append(f"  pool {i['pool']}  venue {i.get('venue')}  quote {i['quote_mint']}  program {i.get('token_program')}")
    s = p["signal"]
    from .spotter import describe
    out.append(f"  signal {s['signal_id']} {s['kind']} from {s['source']} at {iso(s['observed_at'])}: {describe(s)} [baseline: {s.get('baseline_status')}]")
    th = p.get("thesis")
    if th:
        out += [f"  thesis: {th['reason']}", f"  invalidation: {th['invalidation']}",
                f"  expiry: {iso(th['expiry'])}   exit verified: {th['exit_verified']}",
                f"  exit plan: stop below {th['exit_plan']['stop_value_quote']} / target {th['exit_plan']['target_value_quote']} / time stop {iso(th['exit_plan']['time_stop'])}"]
        m = (p.get("evidence") or {}).get("metrics") or {}
        out.append(f"  metrics: impact {m.get('impact_pct')}%  round trip {m.get('round_trip_loss_pct')}%  route-vs-pool price {m.get('price_divergence_pct')}%")
    ch = p.get("challenge")
    if ch:
        out.append(f"  challenger: {'VETO' if ch['veto'] else 'pass'}")
        for c in ch["checks"]:
            out.append(f"    [{c['status']:>4}] {c['check']}: {c['detail']}")
        if ch["resolve_by"]:
            out.append("  would resolve the veto: " + "; ".join(ch["resolve_by"]))
    rk = p.get("risk")
    if rk:
        out.append(f"  risk: {rk['decision']}  {'; '.join(rk['reasons'])}")
        if rk.get("reductions"):
            out.append("    reductions: " + "; ".join(rk["reductions"]))
        out.append(f"    balance: {rk['balance']['value']} ({rk['balance']['source']})")
    pv = p.get("preview")
    if pv and pv.get("text"):
        out.append("")
        out.append(pv["text"])
    out.append(f"  review note: {p.get('review_note')}")
    return "\n".join(out)


def history(desk, limit: int = 30, plan_id: str | None = None) -> str:
    evs = [e for e in desk.journal.events() if e["type"] not in ("market.observation", "signal.duplicate")]
    if plan_id:
        evs = [e for e in evs if (e.get("plan_id") or "").startswith(plan_id)]
    out = [f"HISTORY (last {limit} events; observations and duplicates omitted; UTC)"]
    for e in evs[-limit:]:
        tr = f"{e['before']} -> {e['after']}" if e["type"] == "plan.update" else ""
        out.append(f"  #{e['seq']} {iso(e['ts'])} {e['role']:<14} {e['type']:<12} {e.get('plan_id') or '':<14} {tr:<22} {str(e['reason'])[:110]}")
    return "\n".join(out)
