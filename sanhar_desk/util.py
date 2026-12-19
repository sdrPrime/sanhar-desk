from __future__ import annotations
import datetime as dt
import hashlib
import json
import re
import time
import urllib.parse

CHAIN = "solana"
_SECRET_QS_RE = re.compile(r'([?&](?:api[-_]?key|key|token|auth|secret|apikey)=)[^&\s"\x27<>)]+', re.I)
_URL_CREDS_RE = re.compile(r"(https?://)[^/@\s]+@", re.I)


def now() -> float:
    return time.time()


def iso(ts: float | None) -> str:
    if ts is None:
        return "n/a"
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str | None) -> float | None:
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def sha(*parts: object) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()


def short(addr: str | None, n: int = 4) -> str:
    if not addr:
        return "?"
    return addr if len(addr) <= 2 * n + 1 else f"{addr[:n]}..{addr[-n:]}"


def fnum(x) -> float | None:
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


def canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def utc_day(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d")


def redact_url(url: str | None) -> str:
    """Return scheme + host only, stripping userinfo, path tokens, and query params."""
    if not url:
        return ""
    try:
        p = urllib.parse.urlparse(str(url).strip())
        if not p.scheme or not p.hostname:
            return "<redacted>"
        port = f":{p.port}" if p.port else ""
        return f"{p.scheme}://{p.hostname}{port}"
    except Exception:
        return "<redacted>"


def redact_secret_text(text: str) -> str:
    """Scrub query-string API keys and URL credentials from log/error text."""
    s = str(text or "")
    s = _URL_CREDS_RE.sub(r"\1***@", s)
    s = _SECRET_QS_RE.sub(r"\1***", s)
    return s
