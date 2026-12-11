"""Coordinator: runs the six roles, enforces transitions, journals everything.

Plan state is rebuilt from the journal on start, so a restart shows the same plans.
"""
from __future__ import annotations
import copy

from .execution import LockedExecutionAdapter
from .http import HttpError
from .journal import Journal, JournalError
from .roles import challenger, operator, researcher, risk, spotter
from .state import TERMINAL, State, check_transition
from .util import CHAIN, sha, utc_day


class Desk:
    def __init__(self, cfg, journal: Journal, market, routing, clock):
        self.cfg, self.journal, self.market, self.routing, self.clock = cfg, journal, market, routing, clock
        self.execution = LockedExecutionAdapter()
        self.halted_reason: str | None = None
        self.last_cycle: dict | None = None
        self.rebuild()

    # ---------------- state from journal ----------------
    def rebuild(self) -> None:
        self.plans: dict[str, dict] = {}
        self.seen: set[str] = set()
        self.baselines: dict[str, dict] = {}
        self.paused, self.pause_reason = False, None
        self.feed_times: dict[str, float] = {}
        self.signals: dict[str, dict] = {}
        for ev in self.journal.events():
            t, d = ev["type"], ev.get("data") or {}
            if t == "market.observation":
                o = d["observation"]
                self.baselines[o["pool"]] = o
                self.feed_times[o["source"]] = max(self.feed_times.get(o["source"], 0), o["fetched_at"])
            elif t == "signal.new":
                self.seen.add(d["signal"]["signal_id"])
                self.signals[d["signal"]["signal_id"]] = d["signal"]
            elif "plan" in d:
                self.plans[ev["plan_id"]] = d["plan"]
            elif t == "desk.pause":
                self.paused, self.pause_reason = True, ev["reason"]
            elif t == "desk.resume":
                self.paused, self.pause_reason = False, None

    def _jr(self, *a, **k):
        if self.halted_reason:
            raise JournalError(self.halted_reason)
        try:
            return self.journal.append(*a, **k)
        except JournalError as e:
            self.halted_reason = f"journal failure, progression paused: {e}"
            raise

    def _move(self, plan: dict, target: State | None, role: str, reason: str, **updates) -> dict:
        """Apply role output to a plan. Writes the journal first; memory changes only if the write succeeded."""
        new = copy.deepcopy(plan)
        new.update(updates)
        new.setdefault("attestations", {})[role] = plan["version"]
        before = plan["state"]
        if target is not None and State(target).value != before:
            proposed = dict(plan, attestations=dict(plan.get("attestations", {}), **{role: plan["version"]}))
            check_transition(proposed, State(target), role, plan["version"])
            new["state"] = State(target).value
        new["updated_at"] = self.clock()
        self._jr("plan.update", role, plan_id=plan["plan_id"], version=plan["version"], reason=reason,
                 before=before, after=new["state"], data={"plan": new})
        self.plans[plan["plan_id"]] = new
        return new

    # ---------------- commands ----------------
    def pause(self, reason: str = "operator pause") -> None:
        self._jr("desk.pause", "operator", reason=reason)
        self.paused, self.pause_reason = True, reason

    def resume(self) -> None:
        self._jr("desk.resume", "operator", reason="operator resume")
        self.paused, self.pause_reason = False, None

    def expire_plans(self) -> list[str]:
        out = []
        now = self.clock()
        for p in list(self.plans.values()):
            if State(p["state"]) not in TERMINAL and now >= p["expires_at"]:
                self._move(p, State.EXPIRED, "coordinator", "plan passed its expiry")
                out.append(p["plan_id"])
        return out

    def open_plans(self) -> list[dict]:
        return [p for p in self.plans.values() if p["state"] == State.SIZED.value]

    def active_mints(self) -> set[str]:
        return {p["instrument"]["mint"] for p in self.plans.values() if State(p["state"]) not in TERMINAL}

    def run_cycle(self, max_candidates: int | None = None, observations: list | None = None) -> dict:
        summary = {"started": self.clock(), "observations": 0, "new_signals": 0, "duplicates": 0,
                   "researched": [], "errors": [], "expired": []}
        self.last_cycle = summary
        if self.halted_reason:
            summary["errors"].append(self.halted_reason)
            return summary
        try:
            summary["expired"] = self.expire_plans()
            if observations is None:
                observations = []
                try:
                    observations += self.market.new_pools(self.cfg.new_pool_pages)
                except HttpError as e:
                    summary["errors"].append(f"geckoterminal: {e}")
                if self.cfg.watchlist_mints:
                    try:
                        observations += self.market.watch_observations(self.cfg.watchlist_mints)
                    except HttpError as e:
                        summary["errors"].append(f"dexscreener watchlist: {e}")
            new, dupes = spotter.detect(spotter.SpotterInput(
                observations=observations, baselines=dict(self.baselines), seen_signal_ids=frozenset(self.seen),
                pool_allowlist=tuple(self.cfg.pool_allowlist), now=self.clock()))
            for o in observations:
                self._jr("market.observation", "spotter", reason=o["source"], data={"observation": o})
                self.baselines[o["pool"]] = o
                self.feed_times[o["source"]] = max(self.feed_times.get(o["source"], 0), o["fetched_at"])
            for s in dupes:
                self._jr("signal.duplicate", "spotter", reason=f"duplicate {s['signal_id']}",
                         refs=[s["signal_id"]], data={"signal_id": s["signal_id"]})
            for s in new:
                self._jr("signal.new", "spotter", reason=s["kind"], refs=[s["signal_id"]], data={"signal": s})
                self.seen.add(s["signal_id"])
                self.signals[s["signal_id"]] = s
            summary.update(observations=len(observations), new_signals=len(new), duplicates=len(dupes))
            obs_by_pool = {o["pool"]: o for o in observations}
            limit = self.cfg.max_candidates if max_candidates is None else max_candidates
            picked, mints = [], set(self.active_mints())
            for s in new:
                if len(picked) >= limit:
                    break
                if s["mint"] in mints or s["mint"] == self.cfg.quote_asset_mint:
                    continue
                mints.add(s["mint"])
                picked.append(s)
            for s in picked:
                try:
                    p = self.process_signal(s, obs_by_pool[s["pool"]])
                    summary["researched"].append((p["plan_id"], p["state"], p.get("review_note")))
                except HttpError as e:
                    summary["errors"].append(f"{s['signal_id']}: {e}")
        except JournalError as e:
            summary["errors"].append(str(e))
        summary["finished"] = self.clock()
        return summary

    def process_signal(self, s: dict, obs: dict) -> dict:
        cfg, now = self.cfg, self.clock()
        n = sum(1 for p in self.plans.values() if p["instrument"]["mint"] == s["mint"]) + 1
        pid = "P-" + sha(CHAIN, s["mint"], s["pool"])[:8] + f"-{n}"
        instrument = {"chain": CHAIN, "mint": s["mint"], "pool": s["pool"], "venue": s.get("venue"),
                      "quote_mint": s["quote_mint"], "token_program": None, "symbol": s.get("symbol"),
                      "token_decimals": obs.get("token_decimals")}
        check_transition(None, State.OBSERVED, "spotter", 1)
        plan = {"plan_id": pid, "version": 1, "state": State.OBSERVED.value, "created_at": now,
                "updated_at": now, "expires_at": now + cfg.plan_ttl_minutes * 60, "instrument": instrument,
                "signal": s, "attestations": {"spotter": 1}, "review_note": "awaiting research"}
        self._jr("plan.update", "spotter", plan_id=pid, version=1, reason=f"signal {s['signal_id']}",
                 before=None, after="OBSERVED", refs=[s["signal_id"]], data={"plan": plan})
        self.plans[pid] = plan
        # RESEARCHER
        res = researcher.research(researcher.ResearchInput(
            plan_id=pid, version=1, signal=s, observation=obs, size_base_units=cfg.base_units(cfg.max_order_debit),
            quote_mint=cfg.quote_asset_mint, quote_symbol=cfg.quote_asset_symbol, quote_decimals=cfg.quote_asset_decimals,
            slippage_bps=cfg.max_slippage_bps, plan_ttl_minutes=cfg.plan_ttl_minutes, stop_loss_pct=cfg.stop_loss_pct,
            take_profit_pct=cfg.take_profit_pct, min_quote_depth=cfg.min_quote_depth), self.market, self.routing, self.clock)
        ev, th = res["evidence"], res["thesis"]
        inst = dict(plan["instrument"], token_program=ev.get("token_program"),
                    token_decimals=ev.get("token_decimals", instrument["token_decimals"]))
        if not th["exit_verified"]:
            return self._move(plan, None, "researcher", th["under_review_reason"], evidence=ev, thesis=th,
                              instrument=inst, expires_at=th["expiry"], review_note=f"under review: {th['under_review_reason']}")
        plan = self._move(plan, State.REVIEWED, "researcher", th["reason"], evidence=ev, thesis=th,
                          instrument=inst, expires_at=th["expiry"], review_note="thesis written")
        # CHALLENGER (raw evidence first, independent holder lookup)
        ch = challenger.challenge(challenger.ChallengeInput(
            plan_id=pid, version=1, evidence=ev, thesis=th, known_tickers=cfg.known_tickers,
            min_pool_age_minutes=cfg.min_pool_age_minutes, min_quote_depth=cfg.min_quote_depth,
            max_quote_age_seconds=cfg.max_quote_age_seconds, max_spread_pct=cfg.max_spread_pct,
            max_price_divergence_pct=cfg.max_price_divergence_pct, max_top_holder_pct=cfg.max_top_holder_pct,
            max_top10_holder_pct=cfg.max_top10_holder_pct), self.market, self.clock)
        if ch["veto"]:
            return self._move(plan, State.VETOED, "challenger", "; ".join(ch["veto_reasons"]), challenge=ch,
                              review_note="vetoed: " + "; ".join(ch["veto_reasons"][:3]))
        plan = self._move(plan, None, "challenger", "challenge passed", challenge=ch, review_note="challenge passed")
        # RISK MANAGER
        rk = risk.assess(risk.RiskInput(
            plan_id=pid, version=1, mint=s["mint"], quote_mint=cfg.quote_asset_mint, quote_decimals=cfg.quote_asset_decimals,
            token_decimals=inst.get("token_decimals"), challenger_passed=not ch["veto"], balance=cfg.preview_balance,
            balance_source="PLACEHOLDER preview_balance (no wallet wired)", committed_exposure_token=0.0,
            reserved=0.0, realized_loss_today=self.realized_loss_today(), open_plans=len(self.open_plans()),
            max_order_debit=cfg.max_order_debit, max_token_exposure=cfg.max_token_exposure,
            daily_loss_limit=cfg.daily_loss_limit, max_open_plans=cfg.max_open_plans,
            max_price_impact_pct=cfg.max_price_impact_pct, max_spread_pct=cfg.max_spread_pct,
            max_slippage_bps=cfg.max_slippage_bps, network_reserve=cfg.network_reserve,
            est_network_fee=cfg.est_network_fee, min_order=cfg.min_order), self.routing, self.clock)
        if rk["decision"] == "BLOCK":
            return self._move(plan, State.REJECTED, "risk_manager", "; ".join(rk["reasons"]), risk=rk,
                              review_note="risk blocked: " + "; ".join(rk["reasons"]))
        if rk["decision"] == "DEFER" or self.paused:
            why = "desk paused: no new previews" if self.paused else "; ".join(rk["reasons"])
            return self._move(plan, None, "risk_manager", why, risk=rk, review_note=f"waiting: {why}")
        plan = self._move(plan, State.SIZED, "risk_manager", "; ".join(rk["reasons"] + rk["reductions"]), risk=rk,
                          review_note=("sized (reduced)" if rk["reduced"] else "sized"))
        # ORDER OPERATOR - preview only
        pv = operator.build_preview(operator.PreviewInput(
            plan=plan, risk=rk, journaled=True, quote_symbol=cfg.quote_asset_symbol, quote_decimals=cfg.quote_asset_decimals,
            max_quote_age_seconds=cfg.max_quote_age_seconds, est_network_fee=cfg.est_network_fee, now=self.clock()),
            self.routing, self.clock)
        return self._move(plan, None, "order_operator", f"preview {pv['status']}", preview=pv,
                          review_note=f"order preview {pv['status']} (execution locked)")

    def realized_loss_today(self) -> float:
        """Realized losses plus fee debits for today's UTC day. Release 1 has no fills, so 0."""
        today = utc_day(self.clock())
        total = 0.0
        for ev in self.journal.events():
            if ev["type"] == "fill.confirmed" and utc_day(ev["ts"]) == today:
                total += ev["data"].get("loss_incl_fees", 0.0)
        return total

    def request_execution(self, plan_id: str):
        """Any attempt to go past a preview ends here."""
        return self.execution.submit(plan_id)
