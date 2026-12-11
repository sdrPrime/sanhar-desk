"""Plan state machine. Agents may propose transitions; this code enforces them."""
from __future__ import annotations
from enum import Enum

from .execution import ExecutionLocked, LOCK_REASON


class State(str, Enum):
    OBSERVED = "OBSERVED"
    REVIEWED = "REVIEWED"
    VETOED = "VETOED"
    SIZED = "SIZED"
    AWAITING_SIGNATURE = "AWAITING_SIGNATURE"
    SUBMITTING = "SUBMITTING"
    UNRESOLVED = "UNRESOLVED"
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


TERMINAL = {State.VETOED, State.REJECTED, State.EXPIRED, State.CONFIRMED}
# Release 1: no plan may enter any state at or beyond AWAITING_SIGNATURE.
EXECUTION_STATES = {State.AWAITING_SIGNATURE, State.SUBMITTING, State.UNRESOLVED, State.CONFIRMED}

ALLOWED: dict[tuple[State | None, State], set[str]] = {
    (None, State.OBSERVED): {"spotter"},
    (State.OBSERVED, State.REVIEWED): {"researcher"},
    (State.OBSERVED, State.VETOED): {"challenger"},
    (State.REVIEWED, State.VETOED): {"challenger"},
    (State.REVIEWED, State.SIZED): {"risk_manager"},
    (State.REVIEWED, State.REJECTED): {"risk_manager"},
    (State.SIZED, State.REJECTED): {"risk_manager", "order_operator"},
    (State.OBSERVED, State.EXPIRED): {"coordinator"},
    (State.REVIEWED, State.EXPIRED): {"coordinator"},
    (State.SIZED, State.EXPIRED): {"coordinator"},
}

# Attestations (role results for the current version) required before entering a state.
REQUIRED_ATTESTATIONS = {
    State.REVIEWED: {"spotter", "researcher"},
    State.SIZED: {"spotter", "researcher", "challenger"},
}


class TransitionError(Exception):
    pass


def check_transition(plan: dict | None, target: State, role: str, evidence_version: int) -> None:
    target = State(target)
    if target in EXECUTION_STATES:
        raise ExecutionLocked(f"{target.value} is unreachable. {LOCK_REASON}")
    current = State(plan["state"]) if plan else None
    roles = ALLOWED.get((current, target))
    if roles is None:
        raise TransitionError(f"transition {current} -> {target.value} is not allowed")
    if role not in roles:
        raise TransitionError(f"role {role} may not move a plan {current} -> {target.value}")
    plan_version = plan["version"] if plan else evidence_version
    if evidence_version != plan_version:
        raise TransitionError(f"evidence is for v{evidence_version}, plan is v{plan_version}")
    if plan is not None:
        att = plan.get("attestations", {})
        for need in REQUIRED_ATTESTATIONS.get(target, set()):
            if att.get(need) != plan_version:
                raise TransitionError(f"missing {need} attestation for v{plan_version}")
