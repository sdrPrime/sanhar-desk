"""Execution adapter - LOCKED in Release 1.

There is no signing code, no key or seed handling and no transaction submission anywhere
in this project. This module exists so the pipeline has a single, explicit place that
refuses execution. Nothing in configuration can unlock it: the lock is a code constant and
no code path reads a flag to bypass it. Integrating real execution is a future release that
needs Dhaval's explicit authorization and his own wallet signature.
"""
from __future__ import annotations

EXECUTION_LOCKED = True
LOCK_REASON = ("Release 1 is watch-only: execution adapter is locked in code. "
               "No signing, no key handling, no submission.")


class ExecutionLocked(RuntimeError):
    pass


class LockedExecutionAdapter:
    locked = True

    def request_signature(self, *args, **kwargs):
        raise ExecutionLocked(LOCK_REASON)

    def submit(self, *args, **kwargs):
        raise ExecutionLocked(LOCK_REASON)

    def reconcile(self, *args, **kwargs):
        raise ExecutionLocked(LOCK_REASON)

    def status(self) -> dict:
        return {"locked": True, "reason": LOCK_REASON, "unresolved_signatures": 0,
                "pending_operator_actions": 0}
