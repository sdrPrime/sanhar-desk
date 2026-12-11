"""Acceptance replays with labeled synthetic fixtures."""
import pytest

from sanhar_desk.coordinator import Desk
from sanhar_desk.fixtures import Clock, fixture_config, make_desk, world
from sanhar_desk.journal import Journal, JournalError
from sanhar_desk.roles import recorder
from sanhar_desk.state import State, TransitionError, check_transition


def _plan(desk, label):
    m = world()[label].mint
    return next(p for p in desk.plans.values() if p["instrument"]["mint"] == m)


def _reason(desk, plan_id):
    return [e["reason"] for e in desk.journal.events() if e.get("plan_id") == plan_id][-1]


@pytest.mark.parametrize("label,state,why", [
    ("copied_ticker", "VETOED", "copied_ticker"),
    ("thin_pool", "VETOED", "thin executable depth"),
    ("stale_quote", "VETOED", "stale"),
    ("freeze", "VETOED", "freeze authority"),
    ("new_pool", "VETOED", "pool age"),
    ("blocked_exit", "OBSERVED", "exit unverified"),
    ("good", "SIZED", "preview PREVIEW_READY"),
])
def test_case_lands_in_expected_stage_with_reason(tmp_path, label, state, why):
    desk = make_desk(str(tmp_path / "j.jsonl"), [label])
    desk.run_cycle()
    p = _plan(desk, label)
    assert p["state"] == state
    assert why in _reason(desk, p["plan_id"])


def test_remediable_veto_explains_resolution(tmp_path):
    desk = make_desk(str(tmp_path / "j.jsonl"), ["new_pool"])
    desk.run_cycle()
    assert any("at least 30.0 min old" in r for r in _plan(desk, "new_pool")["challenge"]["resolve_by"])


def test_holder_lookup_failure_vetoes(tmp_path):
    desk = make_desk(str(tmp_path / "j.jsonl"), ["good"], holders_fail=True)
    desk.run_cycle()
    p = _plan(desk, "good")
    assert p["state"] == "VETOED" and "holder concentration" in p["review_note"]


def test_reduced_size(tmp_path):
    desk = make_desk(str(tmp_path / "j.jsonl"), ["reduce_size"])
    desk.run_cycle()
    p = _plan(desk, "reduce_size")
    assert p["state"] == "SIZED" and p["risk"]["reduced"] is True
    assert p["risk"]["final_size"] < desk.cfg.max_order_debit
    assert p["risk"]["metrics"]["impact_pct"] <= desk.cfg.max_price_impact_pct


def test_balance_cap_reduces_and_never_raises(tmp_path):
    desk = make_desk(str(tmp_path / "j.jsonl"), ["good"], cfg=fixture_config(preview_balance=0.04))
    desk.run_cycle()
    p = _plan(desk, "good")
    assert p["risk"]["final_size"] <= 0.04 - 0.01 - 0.0001 + 1e-9


def test_duplicate_signal_creates_one_plan(tmp_path):
    desk = make_desk(str(tmp_path / "j.jsonl"), ["good"])
    desk.run_cycle()
    s2 = desk.run_cycle()
    assert len(desk.plans) == 1 and s2["duplicates"] >= 1 and s2["new_signals"] == 0


def test_expiry(tmp_path):
    c = Clock()
    desk = make_desk(str(tmp_path / "j.jsonl"), ["good"], clock=c)
    desk.run_cycle()
    c.t += desk.cfg.plan_ttl_minutes * 60 + 1
    assert desk.expire_plans() == [_plan(desk, "good")["plan_id"]]
    assert _plan(desk, "good")["state"] == "EXPIRED"


def test_max_open_plans_defers(tmp_path):
    desk = make_desk(str(tmp_path / "j.jsonl"), ["good", "reduce_size"])
    desk.run_cycle()
    states = sorted(p["state"] for p in desk.plans.values())
    assert states == ["REVIEWED", "SIZED"]
    assert any("open plans" in (p.get("review_note") or "") for p in desk.plans.values())


def test_pause_blocks_new_previews_but_ingestion_continues(tmp_path):
    desk = make_desk(str(tmp_path / "j.jsonl"), ["good"])
    desk.pause("test")
    s = desk.run_cycle()
    p = _plan(desk, "good")
    assert s["observations"] == 1 and p["state"] == "REVIEWED" and "paused" in p["review_note"]
    assert "PAUSED" in recorder.status(desk)
    desk.resume()
    assert "running" in recorder.status(desk)


def test_journal_failure_halts_progression(tmp_path, monkeypatch):
    desk = make_desk(str(tmp_path / "j.jsonl"), ["good"])
    calls = {"n": 0}
    orig = desk.journal._write

    def flaky(line):
        calls["n"] += 1
        if calls["n"] > 3:
            raise OSError("disk full")
        orig(line)
    monkeypatch.setattr(desk.journal, "_write", flaky)
    s = desk.run_cycle()
    assert any("journal" in e for e in s["errors"])
    assert all(p["state"] in ("OBSERVED",) for p in desk.plans.values())
    assert desk.halted_reason and "HALTED" in recorder.status(desk)
    assert desk.run_cycle()["observations"] == 0


def test_restart_shows_same_plan(tmp_path):
    path = str(tmp_path / "j.jsonl")
    desk = make_desk(path, ["good"])
    desk.run_cycle()
    before = dict(_plan(desk, "good"))
    desk2 = make_desk(path, ["good"])
    after = _plan(desk2, "good")
    assert (after["plan_id"], after["version"], after["state"]) == (before["plan_id"], before["version"], before["state"])
    assert desk2.run_cycle()["new_signals"] == 0


def test_role_permissions():
    plan = {"plan_id": "P", "version": 1, "state": "VETOED", "attestations": {"spotter": 1, "researcher": 1, "challenger": 1}}
    with pytest.raises(TransitionError):  # researcher cannot override a veto
        check_transition(plan, State.REVIEWED, "researcher", 1)
    rev = dict(plan, state="REVIEWED")
    with pytest.raises(TransitionError):  # spotter cannot size
        check_transition(rev, State.SIZED, "spotter", 1)
    with pytest.raises(TransitionError):  # recorder cannot advance
        check_transition(rev, State.SIZED, "recorder", 1)
    with pytest.raises(TransitionError):  # stale evidence version
        check_transition(rev, State.SIZED, "risk_manager", 0)
    no_ch = dict(rev, attestations={"spotter": 1, "researcher": 1})
    with pytest.raises(TransitionError):  # risk needs a challenger result for this version
        check_transition(no_ch, State.SIZED, "risk_manager", 1)


def test_reports_render(tmp_path):
    desk = make_desk(str(tmp_path / "j.jsonl"), ["good", "copied_ticker"], cfg=fixture_config(max_open_plans=2))
    desk.run_cycle()
    assert "LOCKED" in recorder.status(desk)
    assert "SIZED" in recorder.candidates(desk) and "VETOED" in recorder.candidates(desk)
    txt = recorder.review(desk, _plan(desk, "good")["plan_id"])
    assert "ORDER PREVIEW - NOT EXECUTABLE" in txt and "Recipient: not set" in txt
    assert "VETOED" in recorder.history(desk)
