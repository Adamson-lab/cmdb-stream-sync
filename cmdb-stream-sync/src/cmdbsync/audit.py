"""Tamper-evident audit trail: every CMDB write batch is hash-chained (SHA-256).
Editing or deleting any past line breaks verification from that point on."""
from __future__ import annotations
import hashlib
import json
import threading
import time

GENESIS = "0" * 64


class AuditLog:
    def __init__(self, path):
        self.path, self.lock = path, threading.Lock()
        self.seq, self.prev = 0, GENESIS
        open(path, "a").close()
        ok, n, _ = verify(path)
        if ok and n:
            with open(path) as f:
                last = json.loads(f.readlines()[-1])
            self.seq, self.prev = last["seq"], last["hash"]

    def append(self, action, detail):
        with self.lock:
            self.seq += 1
            body = {"seq": self.seq, "ts": time.time(), "action": action, "detail": detail, "prev": self.prev}
            h = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
            with open(self.path, "a") as f:
                f.write(json.dumps({**body, "hash": h}) + "\n")
            self.prev = h


def verify(path):
    """Returns (ok, entries_checked, first_bad_seq)."""
    prev, n = GENESIS, 0
    with open(path) as f:
        for line in f:
            e = json.loads(line)
            h = e.pop("hash")
            if e["prev"] != prev or hashlib.sha256(json.dumps(e, sort_keys=True).encode()).hexdigest() != h:
                return False, n, e["seq"]
            prev, n = h, n + 1
    return True, n, None
