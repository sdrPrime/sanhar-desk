"""Proof that execution is locked in Release 1."""
import os
import re
import pytest

from sanhar_desk.execution import EXECUTION_LOCKED, ExecutionLocked, LockedExecutionAdapter
from sanhar_desk.fixtures import make_desk
from sanhar_desk.market import MarketAdapter
from sanhar_desk.state import EXECUTION_STATES, State, check_transition

PKG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sanhar_desk")


def test_lock_constant_and_adapter_refuses():
    assert EXECUTION_LOCKED is True
    a = LockedExecutionAdapter()
    for fn in (a.request_signature, a.submit, a.reconcile):
        with pytest.raises(ExecutionLocked):
            fn("anything", force=True)


@pytest.mark.parametrize("target", sorted(EXECUTION_STATES, key=lambda s: s.value))
@pytest.mark.parametrize("role", ["spotter", "researcher", "challenger", "risk_manager", "order_operator", "recorder", "coordinator", "operator"])
def test_no_role_can_reach_execution_states(target, role):
    plan = {"plan_id": "P", "version": 1, "state": "SIZED",
            "attestations": {r: 1 for r in ["spotter", "researcher", "challenger", "risk_manager", "order_operator"]}}
    with pytest.raises(ExecutionLocked):
        check_transition(plan, target, role, 1)


def test_full_pipeline_stops_at_preview_and_submit_is_blocked(tmp_path):
    desk = make_desk(str(tmp_path / "j.jsonl"), ["good"])
    desk.run_cycle()
    (p,) = desk.plans.values()
    assert p["state"] == "SIZED"
    assert p["preview"]["status"] == "PREVIEW_READY" and p["preview"]["executable"] is False
    with pytest.raises(ExecutionLocked):
        desk.request_execution(p["plan_id"])
    with pytest.raises(ExecutionLocked):  # two concurrent submit attempts: both refused, no transaction
        desk.request_execution(p["plan_id"])
    states = {e.get("after") for e in desk.journal.events()}
    assert not states & {s.value for s in EXECUTION_STATES}


def test_rpc_allowlist_blocks_writes():
    m = MarketAdapter(http=None, quote_mint="x", rpc_url="http://unused", clock=lambda: 0)
    for method in ("sendTransaction", "sendRawTransaction", "simulateTransaction", "requestAirdrop"):
        with pytest.raises(PermissionError):
            m.rpc(method, [])


FORBIDDEN = [r"sendTransaction\b(?!\", \"sendRawTransaction)", r"signTransaction", r"sign_transaction", r"Keypair\(",
             r"from_secret_key", r"mnemonic\(", r"/swap/v1/swap\b", r"/swap-instructions", r"solders", r"solana\.rpc",
             r"nacl", r"ed25519", r"base58\.b58decode"]


def test_source_has_no_signing_or_submit_code():
    hits = []
    for root, _, files in os.walk(PKG):
        for fn in files:
            if not fn.endswith(".py"):
                continue
            text = open(os.path.join(root, fn)).read()
            for pat in FORBIDDEN:
                if re.search(pat, text):
                    hits.append((fn, pat))
    assert hits == []


def test_only_quote_endpoint_used():
    text = open(os.path.join(PKG, "routing.py")).read()
    assert "/swap/v1/quote" in text
    assert re.findall(r"https://[^\"']+", text) == ["https://lite-api.jup.ag/swap/v1/quote"]
