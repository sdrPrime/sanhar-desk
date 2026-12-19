"""Rate-limited, read-only JSON client (GET, plus POST used only for read-only JSON-RPC)."""
from __future__ import annotations
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .util import redact_secret_text

USER_AGENT = "sanhar-desk/0.1 (watch-only; public read-only data)"
RETRYABLE = (429, 500, 502, 503, 504)


class HttpError(Exception):
    def __init__(self, msg: str, status: int | None = None):
        super().__init__(redact_secret_text(msg))
        self.status = status


class RateLimitedClient:
    """Per-host minimum spacing, a fixed retry budget and provider backoff (Retry-After)."""

    def __init__(self, min_interval: dict[str, float] | None = None, retries: int = 3,
                 timeout: float = 15.0, sleep=time.sleep, clock=time.monotonic):
        self.min_interval = min_interval or {}
        self.retries = retries
        self.timeout = timeout
        self.sleep = sleep
        self.clock = clock
        self._last: dict[str, float] = {}
        self.calls = 0

    def _throttle(self, host: str) -> None:
        gap = self.min_interval.get(host, 0.5)
        last = self._last.get(host)
        if last is not None:
            wait = gap - (self.clock() - last)
            if wait > 0:
                self.sleep(wait)
        self._last[host] = self.clock()

    def _request(self, url: str, payload=None):
        host = urllib.parse.urlparse(url).hostname or ""
        attempt = 0
        while True:
            self._throttle(host)
            headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
            body = None
            if payload is not None:
                body = json.dumps(payload).encode()
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=body, headers=headers,
                                         method="POST" if body is not None else "GET")
            self.calls += 1
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return json.loads(r.read().decode())
            except urllib.error.HTTPError as e:
                if e.code in RETRYABLE and attempt < self.retries:
                    ra = e.headers.get("Retry-After") if e.headers else None
                    try:
                        delay = float(ra) if ra else 2.0 ** attempt
                    except ValueError:
                        delay = 2.0 ** attempt
                    self.sleep(min(delay, 30.0))
                    attempt += 1
                    continue
                detail = ""
                try:
                    detail = redact_secret_text(e.read().decode()[:160])
                except Exception:
                    pass
                raise HttpError(f"HTTP {e.code} from {host} {detail}".strip(), e.code) from None
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ConnectionError) as e:
                if attempt < self.retries:
                    self.sleep(2.0 ** attempt)
                    attempt += 1
                    continue
                raise HttpError(f"{type(e).__name__} from {host}: {redact_secret_text(str(e))}") from None

    def get_json(self, url: str, params: dict | None = None):
        if params:
            url = url + "?" + urllib.parse.urlencode(params)
        return self._request(url)

    def post_json(self, url: str, payload: dict):
        return self._request(url, payload)
