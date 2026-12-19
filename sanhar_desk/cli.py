"""Command line: watch (bounded), status, candidates, review, pause, resume, history, replay, config-check."""
from __future__ import annotations
import argparse
import os
import sys
import time

from . import config as config_mod
from .coordinator import Desk
from .http import RateLimitedClient
from .journal import Journal
from .market import MarketAdapter
from .roles import recorder
from .routing import RoutingAdapter
from .util import now

MAX_CYCLES, MAX_INTERVAL = 10, 300
HOST_SPACING = {"api.geckoterminal.com": 2.2, "api.dexscreener.com": 0.4, "api.jup.ag": 1.1,
                "api.mainnet-beta.solana.com": 0.6}


def build_desk(cfg_path: str) -> Desk:
    cfg = config_mod.load(cfg_path)
    base = os.path.dirname(os.path.abspath(cfg_path))
    jpath = cfg.journal_path if os.path.isabs(cfg.journal_path) else os.path.join(base, cfg.journal_path)
    http = RateLimitedClient(HOST_SPACING)
    return Desk(cfg, Journal(jpath), MarketAdapter(http, cfg.quote_asset_mint, cfg.rpc_url, now),
                RoutingAdapter(http, now), now)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="desk", description="Sanhar memecoin desk - Release 1 (watch-only)")
    ap.add_argument("--config", default=os.environ.get("SANHAR_CONFIG", "config.toml"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("watch", help="run a bounded number of watch cycles, then exit")
    w.add_argument("--cycles", type=int, default=1)
    w.add_argument("--interval", type=float, default=30)
    w.add_argument("--max-candidates", type=int, default=None)
    sub.add_parser("status")
    sub.add_parser("candidates")
    r = sub.add_parser("review")
    r.add_argument("plan_id")
    p = sub.add_parser("pause")
    p.add_argument("--reason", default="operator pause")
    sub.add_parser("resume")
    h = sub.add_parser("history")
    h.add_argument("--limit", type=int, default=30)
    h.add_argument("--plan", default=None)
    rp = sub.add_parser("replay", help="replay the labeled synthetic acceptance fixtures into a separate journal")
    rp.add_argument("--journal", default="data/fixtures-journal.jsonl")
    sub.add_parser("config-check")
    a = ap.parse_args(argv)

    if a.cmd == "replay":
        from .fixtures import replay_all
        print(replay_all(a.journal))
        return 0
    if not os.path.exists(a.config):
        print(f"config not found: {a.config}. Copy config.example.toml to config.toml first.", file=sys.stderr)
        return 2
    if a.cmd == "config-check":
        cfg = config_mod.load(a.config)
        print(f"config OK. placeholders still in use ({len(cfg.placeholders)}/14): {', '.join(cfg.placeholders)}")
        print(f"rpc: {cfg.rpc_url_redacted} ({'custom' if cfg.rpc_is_custom else 'public'})")
        print("execution: LOCKED in code (no setting can enable it)")
        return 0
    desk = build_desk(a.config)
    if a.cmd == "watch":
        cycles = max(1, min(a.cycles, MAX_CYCLES))
        interval = max(5.0, min(a.interval, MAX_INTERVAL))
        for i in range(cycles):
            s = desk.run_cycle(a.max_candidates)
            print(f"cycle {i + 1}/{cycles}: {s['observations']} observations, {s['new_signals']} new signals, "
                  f"{s['duplicates']} duplicates, researched {len(s['researched'])}, errors {s['errors'] or 'none'}")
            for pid, st, note in s["researched"]:
                print(f"   {pid}: {st} - {note}")
            if i + 1 < cycles:
                time.sleep(interval)
        print("watch finished (bounded run; no background process left running)")
    elif a.cmd == "status":
        print(recorder.status(desk))
    elif a.cmd == "candidates":
        print(recorder.candidates(desk))
    elif a.cmd == "review":
        print(recorder.review(desk, a.plan_id))
    elif a.cmd == "pause":
        desk.pause(a.reason)
        print(f"PAUSED: {a.reason}. Ingestion and research continue; no new sized previews. Resume with './desk resume'.")
    elif a.cmd == "resume":
        desk.resume()
        print("RESUMED (execution remains locked)")
    elif a.cmd == "history":
        print(recorder.history(desk, a.limit, a.plan))
    return 0
