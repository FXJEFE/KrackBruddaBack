"""Polite HTTP with backoff, a request budget, and injectable transport for tests."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from signals.config import UA, env_int, redact


class Budget:
    def __init__(self, limit=None):
        self.limit = env_int("SIGNALS_REQUEST_BUDGET", 80) if limit is None else int(limit)
        self.used = 0

    def take(self):
        if self.used >= self.limit:
            raise RuntimeError("signal request budget exhausted")
        self.used += 1


class Http:
    def __init__(self, fetch=None, budget=None, min_interval=0.0, sleeper=time.sleep, now=time.time):
        self.fetch = fetch or default_fetch
        self.budget = budget or Budget()
        self.min_interval = float(min_interval)
        self.sleeper = sleeper
        self.now = now
        self._last = {}

    def _pace(self, host):
        if self.min_interval <= 0:
            return
        prev = self._last.get(host, 0)
        wait = self.min_interval - (self.now() - prev)
        if wait > 0:
            self.sleeper(wait)
        self._last[host] = self.now()

    def request(self, url, headers=None, data=None, method=None, timeout=20, retries=3, host=None):
        self.budget.take()
        host = host or urllib.parse.urlparse(url).netloc
        self._pace(host)
        hdrs = {"User-Agent": UA, "Accept": "application/json", **(headers or {})}
        last_err = None
        for n in range(retries):
            try:
                status, resp_headers, body = self.fetch(url, headers=hdrs, data=data, method=method, timeout=timeout)
            except Exception as e:
                last_err = e
                self.sleeper(min(8, 2 ** n))
                continue
            if status == 429 or status >= 500:
                reset = _retry_after(resp_headers, n)
                self.sleeper(reset)
                last_err = RuntimeError(f"HTTP {status} from {host}")
                continue
            if status >= 400:
                raise RuntimeError(redact(f"HTTP {status} from {host}: {body[:180]!r}"))
            return status, resp_headers, body
        raise RuntimeError(redact(str(last_err or f"request failed: {host}")))

    def get_json(self, url, headers=None, timeout=20, host=None):
        _, _, body = self.request(url, headers=headers, timeout=timeout, host=host)
        if not body:
            return None
        return json.loads(body.decode("utf-8", "replace") if isinstance(body, (bytes, bytearray)) else body)

    def post_form(self, url, form, headers=None, timeout=20, host=None):
        data = urllib.parse.urlencode(form).encode()
        hdrs = {"Content-Type": "application/x-www-form-urlencoded", **(headers or {})}
        _, _, body = self.request(url, headers=hdrs, data=data, method="POST", timeout=timeout, host=host)
        return json.loads(body.decode("utf-8", "replace") if isinstance(body, (bytes, bytearray)) else body)

    def post_json(self, url, payload, headers=None, timeout=20, host=None):
        data = json.dumps(payload).encode()
        hdrs = {"Content-Type": "application/json", **(headers or {})}
        _, _, body = self.request(url, headers=hdrs, data=data, method="POST", timeout=timeout, host=host)
        return json.loads(body.decode("utf-8", "replace") if isinstance(body, (bytes, bytearray)) else body)


def default_fetch(url, headers=None, data=None, method=None, timeout=20):
    req = urllib.request.Request(url, data=data, method=method or ("POST" if data else "GET"), headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in (e.headers.items() if e.headers else [])}, e.read()


def _retry_after(headers, attempt):
    raw = (headers or {}).get("retry-after") or (headers or {}).get("x-rate-limit-reset")
    try:
        val = float(raw)
        if val > 1e9:
            return max(1.0, min(30.0, val - time.time()))
        return max(1.0, min(30.0, val))
    except (TypeError, ValueError):
        return min(8.0, 2 ** attempt)
