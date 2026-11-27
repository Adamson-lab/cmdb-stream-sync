"""Production-grade ServiceNow client: Basic auth (swap for OAuth), retries with exponential backoff + jitter,
Retry-After honoured, paged reads. Works against a real instance or the bundled mock."""
from __future__ import annotations
import base64
import json
import os
import random
import time
import urllib.error
import urllib.request


class SnowError(Exception):
    pass


class SnowClient:
    def __init__(self, base_url, user, password, max_retries=4, backoff=0.25, timeout=20):
        self.base = base_url.rstrip("/")
        self.auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
        self.max_retries, self.backoff, self.timeout = max_retries, backoff, timeout
        self.retries = 0

    @classmethod
    def from_env(cls):
        return cls(os.environ["SNOW_INSTANCE"], os.environ["SNOW_USER"], os.environ["SNOW_PASSWORD"])

    def _req(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        last = None
        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(self.base + path, data=data, method=method,
                                         headers={"Authorization": self.auth, "Content-Type": "application/json",
                                                  "Accept": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return json.loads(r.read() or b"{}"), r.headers
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504):
                    ra = e.headers.get("Retry-After")
                    delay = float(ra) if ra else self.backoff * (2 ** attempt)
                    last = f"HTTP {e.code}"
                else:
                    raise SnowError(f"HTTP {e.code} {path}") from e
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                delay, last = self.backoff * (2 ** attempt), repr(e)
            self.retries += 1
            if attempt < self.max_retries:
                time.sleep(min(delay, 5.0) * (0.5 + random.random()))
        raise SnowError(f"retries exhausted ({last}) {path}")

    def ire_batch(self, items, data_source):
        out, _ = self._req("POST", f"/api/now/identifyreconcile?sysparm_data_source={data_source}", {"items": items})
        return out["result"]["items"]

    def list_cis(self, cls="cmdb_ci", page=500):
        rows, off = [], 0
        while True:
            out, _ = self._req("GET", f"/api/now/table/{cls}?sysparm_limit={page}&sysparm_offset={off}")
            chunk = out["result"]
            rows += chunk
            if len(chunk) < page:
                return rows
            off += page

    def stats(self):
        return self._req("GET", "/api/now/stats")[0]["result"]
