"""Append-only, hash-chained event journal (JSON lines, fsync on every write)."""
from __future__ import annotations
import json
import os
import re

from .util import canon, now, sha

SENSITIVE_KEY = re.compile(r"(secret|private[_-]?key|seed|mnemonic|keypair|password|api[_-]?key|signing)", re.I)


class JournalError(Exception):
    pass


def redact(obj):
    if isinstance(obj, dict):
        return {k: ("[REDACTED]" if SENSITIVE_KEY.search(str(k)) else redact(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    return obj


class Journal:
    def __init__(self, path: str, clock=now):
        self.path = path
        self.clock = clock
        self.last_error: str | None = None
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, exist_ok=True)
        self._seq, self._prev = 0, "GENESIS"
        for ev in self.events():
            self._seq, self._prev = ev["seq"], ev["hash"]

    def append(self, type: str, role: str, plan_id: str | None = None, version: int | None = None,
               reason: str = "", before=None, after=None, refs: list | None = None,
               data: dict | None = None, corrects: int | None = None) -> dict:
        ev = {"seq": self._seq + 1, "ts": self.clock(), "type": type, "role": role,
              "plan_id": plan_id, "version": version, "reason": reason, "before": before,
              "after": after, "refs": refs or [], "corrects": corrects,
              "data": redact(data or {}), "prev_hash": self._prev}
        ev["hash"] = sha(self._prev, canon({k: v for k, v in ev.items() if k != "hash"}))
        try:
            self._write(canon(ev) + "\n")
        except Exception as e:  # any failure blocks state advancement
            self.last_error = f"{e.__class__.__name__}: {e}"
            raise JournalError(f"journal write failed: {self.last_error}") from e
        self._seq, self._prev = ev["seq"], ev["hash"]
        self.last_error = None
        return ev

    def _write(self, line: str) -> None:
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())

    def events(self) -> list[dict]:
        if not os.path.exists(self.path):
            return []
        out, prev = [], "GENESIS"
        with open(self.path, encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                if not line.strip():
                    continue
                ev = json.loads(line)
                body = {k: v for k, v in ev.items() if k != "hash"}
                if ev.get("prev_hash") != prev or sha(prev, canon(body)) != ev.get("hash"):
                    raise JournalError(f"journal hash chain broken at line {n}")
                prev = ev["hash"]
                out.append(ev)
        return out

    def health(self) -> dict:
        try:
            evs = self.events()
            return {"ok": self.last_error is None, "events": len(evs),
                    "last_write": evs[-1]["ts"] if evs else None, "chain_ok": True,
                    "error": self.last_error}
        except Exception as e:
            return {"ok": False, "events": None, "last_write": None, "chain_ok": False, "error": str(e)}
