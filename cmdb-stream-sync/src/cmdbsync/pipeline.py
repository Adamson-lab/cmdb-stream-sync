"""Stream consumer: partitioned (per-resource ordering), idempotent, coalescing, batching, DLQ + replay, audited."""
from __future__ import annotations
import hashlib
import json
import os
import queue
import threading
import time
import zlib
from collections import Counter
from .normalizers import normalize, NormalizationError, UnsupportedEvent
from .schema import CanonicalEvent
from .servicenow import SnowError


class Pipeline:
    def __init__(self, snow, audit, dlq_path, partitions=4, batch_size=50, azure_enrich=None, data_source="CloudStream"):
        self.snow, self.audit, self.dlq_path = snow, audit, dlq_path
        self.azure_enrich, self.data_source, self.batch_size = azure_enrich, data_source, batch_size
        self.queues = [queue.Queue() for _ in range(partitions)]
        self.stats, self.lags = Counter(), []
        self.seen, self.lock = set(), threading.Lock()
        self.stop_flag = threading.Event()
        self.threads = []
        open(dlq_path, "a").close()

    # ---- producer side (edge normalizer) ----
    def ingest(self, raw):
        self._bump("received")
        try:
            ev = normalize(raw, self.azure_enrich)
        except UnsupportedEvent:
            self._bump("ignored_unsupported"); return
        except NormalizationError as e:
            self._dlq("normalization", raw, str(e)); return
        # partition by resource -> all events for one resource are consumed in one thread
        self.queues[zlib.crc32(ev.native_id.lower().encode()) % len(self.queues)].put(ev)

    # ---- consumer side ----
    def start(self):
        for q in self.queues:
            t = threading.Thread(target=self._run, args=(q,), daemon=True)
            t.start(); self.threads.append(t)

    def wait_idle(self):
        for q in self.queues:
            q.join()

    def stop(self):
        self.wait_idle(); self.stop_flag.set()
        for t in self.threads:
            t.join(timeout=2)

    def _run(self, q):
        while not self.stop_flag.is_set():
            try:
                batch = [q.get(timeout=0.05)]
            except queue.Empty:
                continue
            while len(batch) < self.batch_size:
                try: batch.append(q.get_nowait())
                except queue.Empty: break
            try:
                self._process(batch)
            finally:
                for _ in batch: q.task_done()

    def _process(self, batch):
        fresh = []
        for ev in batch:
            with self.lock:
                dup = ev.event_id in self.seen
                self.seen.add(ev.event_id)
            if dup: self._bump("duplicates_dropped")
            else: fresh.append(ev)
        latest = {}                                         # coalesce: many changes to one resource -> one write
        for ev in fresh:
            k = ev.native_id.lower()
            if k not in latest or ev.event_time > latest[k].event_time:
                latest[k] = ev
        self._bump("coalesced", len(fresh) - len(latest))
        evs = list(latest.values())
        if not evs: return
        try:
            results = self.snow.ire_batch([e.to_ire_item() for e in evs], self.data_source)
        except SnowError as e:
            for ev in evs: self._dlq("snow_unavailable", ev.to_dict(), str(e))
            return
        ops, now = Counter(), time.time()
        for ev, r in zip(evs, results):
            op = r.get("operation", "ERROR"); ops[op] += 1; self._bump(op)
            if op == "ERROR": self._dlq("ire_error", ev.to_dict(), r.get("error", ""))
            if op in ("INSERT", "UPDATE"):
                with self.lock: self.lags.append(now - ev.event_time)
            if op == "UPDATE" and r.get("matchedBy") == "name+ip":
                self._bump("adopted_discovery_ci")
        digest = hashlib.sha256("".join(sorted(e.event_id for e in evs)).encode()).hexdigest()[:16]
        self.audit.append("ire_batch", {"source": self.data_source, "count": len(evs), "ops": dict(ops), "digest": digest})

    # ---- DLQ ----
    def _bump(self, k, n=1):
        if n:
            with self.lock: self.stats[k] += n

    def _dlq(self, kind, payload, err):
        self._bump("dlq_" + kind)
        with self.lock, open(self.dlq_path, "a") as f:
            f.write(json.dumps({"kind": kind, "error": err, "ts": time.time(), "payload": payload}) + "\n")

    def replay_dlq(self):
        """Re-drive DLQ entries after the cause is fixed. Safe: IRE timestamp precedence + event_id idempotency."""
        with open(self.dlq_path) as f:
            entries = [json.loads(l) for l in f if l.strip()]
        open(self.dlq_path, "w").close()
        n = 0
        for e in entries:
            if e["kind"] == "snow_unavailable":
                with self.lock: self.seen.discard(e["payload"]["event_id"])
                self.queues[zlib.crc32(e["payload"]["native_id"].lower().encode()) % len(self.queues)].put(CanonicalEvent(**e["payload"]))
            else:
                self.ingest(e["payload"])
            n += 1
        self._bump("dlq_replayed", n)
        return n
