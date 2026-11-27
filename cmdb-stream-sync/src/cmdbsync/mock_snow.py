"""A ServiceNow-compatible mock that implements the IRE contract the pipeline depends on:
   POST /api/now/identifyreconcile?sysparm_data_source=X   (identify -> reconcile -> insert/update/skip)
   GET  /api/now/table/<class>                             (paged read, same envelope as the Table API)
Includes failure injection (429/503/outage). Point SNOW_INSTANCE at a real PDI instead to run against ServiceNow.
IRE behaviours modelled: primary identifier (correlation_id), secondary (name+ip) ADOPTION of Discovery CIs,
per-source timestamp precedence (stale writes skipped), retire-never-delete."""
from __future__ import annotations
import base64
import json
import random
import threading
import uuid
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

META = {"u_source_event_time", "u_source_event_id", "u_ingest_path"}


class CMDBStore:
    def __init__(self):
        self.lock = threading.RLock()
        self.cis, self.last = {}, {}
        self.by_corr, self.by_nameip = {}, {}
        self.ops = Counter()

    def _find(self, cls, v):
        corr = (v.get("correlation_id") or "").lower()
        if corr and (cls, corr) in self.by_corr:
            return self.by_corr[(cls, corr)], "correlation_id"
        name, ip = (v.get("name") or "").lower(), v.get("ip_address") or ""
        if name and ip and (cls, name, ip) in self.by_nameip:
            return self.by_nameip[(cls, name, ip)], "name+ip"
        return None, None

    def _index(self, sid):
        ci = self.cis[sid]; cls = ci["sys_class_name"]
        if ci.get("correlation_id"):
            self.by_corr[(cls, ci["correlation_id"].lower())] = sid
        if ci.get("name") and ci.get("ip_address"):
            self.by_nameip[(cls, ci["name"].lower(), ci["ip_address"])] = sid

    def process(self, item, source):
        cls, v = item.get("className"), dict(item.get("values") or {})
        if not cls or not v:
            return {"operation": "ERROR", "error": "className and values required"}
        ts = float(v.get("u_source_event_time") or 0)
        with self.lock:
            sid, how = self._find(cls, v)
            if sid is None:
                if v.get("install_status") == "7":      # never create a CI just to retire it
                    op = {"className": cls, "sysId": None, "operation": "SKIPPED_DELETE_UNKNOWN"}
                else:
                    sid = uuid.uuid4().hex
                    self.cis[sid] = {"sys_id": sid, "sys_class_name": cls, **v}
                    self.last[(sid, source)] = ts
                    self._index(sid)
                    op = {"className": cls, "sysId": sid, "operation": "INSERT", "matchedBy": None}
            else:
                last = self.last.get((sid, source), 0.0)
                if ts and ts < last:
                    op = {"className": cls, "sysId": sid, "operation": "SKIPPED_STALE", "matchedBy": how}
                else:
                    ci = self.cis[sid]
                    changed = any(ci.get(k) != x for k, x in v.items() if k not in META)
                    ci.update(v)
                    self.last[(sid, source)] = max(ts, last)
                    self._index(sid)
                    op = {"className": cls, "sysId": sid, "operation": "UPDATE" if changed else "NO_CHANGE", "matchedBy": how}
            self.ops[op["operation"]] += 1
            return op


class MockServiceNow:
    def __init__(self, user="admin", password="admin", seed=3, flake=0.04):
        self.store = CMDBStore()
        self.outage = False
        self.rng = random.Random(seed)
        self.flake = flake
        self.requests = Counter()
        self._auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def _send(self, code, obj, headers=None):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers(); self.wfile.write(b)

            def _authed(self):
                if self.headers.get("Authorization") != outer._auth:
                    self._send(401, {"error": {"message": "User Not Authenticated"}}); return False
                return True

            def do_GET(self):
                u = urlparse(self.path)
                if u.path == "/health":
                    return self._send(200, {"status": "ok"})
                if not self._authed(): return
                q = parse_qs(u.query)
                if u.path.startswith("/api/now/table/"):
                    cls = u.path.rsplit("/", 1)[-1]
                    limit, off = int(q.get("sysparm_limit", ["500"])[0]), int(q.get("sysparm_offset", ["0"])[0])
                    with outer.store.lock:
                        rows = [dict(c) for c in outer.store.cis.values() if cls == "cmdb_ci" or c["sys_class_name"] == cls]
                    rows.sort(key=lambda c: c["sys_id"])
                    return self._send(200, {"result": rows[off:off + limit]}, {"X-Total-Count": str(len(rows))})
                if u.path == "/api/now/stats":
                    return self._send(200, {"result": {"ci_count": len(outer.store.cis), "ops": dict(outer.store.ops),
                                                       "requests": dict(outer.requests)}})
                self._send(404, {"error": {"message": "not found"}})

            def do_POST(self):
                u = urlparse(self.path)
                n = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(n) if n else b"{}"
                if not self._authed(): return
                if u.path != "/api/now/identifyreconcile":
                    return self._send(404, {"error": {"message": "not found"}})
                outer.requests["post"] += 1
                if outer.outage:
                    outer.requests["503"] += 1
                    return self._send(503, {"error": {"message": "Instance hibernating / maintenance"}})
                x = outer.rng.random()
                if x < outer.flake / 2:
                    outer.requests["429"] += 1
                    return self._send(429, {"error": {"message": "rate limited"}}, {"Retry-After": "0"})
                if x < outer.flake:
                    outer.requests["503"] += 1
                    return self._send(503, {"error": {"message": "transient"}})
                src = parse_qs(u.query).get("sysparm_data_source", ["unknown"])[0]
                try:
                    items = json.loads(body)["items"]
                except Exception:
                    return self._send(400, {"error": {"message": "invalid payload"}})
                self._send(200, {"result": {"items": [outer.store.process(i, src) for i in items]}})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True

    def start(self):
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def stop(self):
        self.httpd.shutdown(); self.httpd.server_close()


if __name__ == "__main__":
    s = MockServiceNow(); print("mock ServiceNow at", s.start(), "(admin/admin)")
    threading.Event().wait()
