"""End-to-end live demo: mock ServiceNow + 3-cloud simulator + hostile network + ServiceNow outage + reconcile + report."""
from __future__ import annotations
import json
import os
from .audit import AuditLog, verify
from .mock_snow import MockServiceNow
from .pipeline import Pipeline
from .reconcile import measure, reconcile
from .report import build, render_html
from .servicenow import SnowClient
from .simulator import CloudSim, Chaos


def run_demo(size=300, rounds=600, seed=7, out_dir="out", baseline_hours=24, outage=True, log=print):
    os.makedirs(out_dir, exist_ok=True)
    audit_p, dlq_p = f"{out_dir}/audit.jsonl", f"{out_dir}/dlq.jsonl"
    for p in (audit_p, dlq_p):
        if os.path.exists(p): os.remove(p)
    srv = MockServiceNow(); url = srv.start()
    snow = SnowClient(url, "admin", "admin", backoff=0.02)
    sim, chaos = CloudSim(seed, size), Chaos(seed + 6)
    pipe = Pipeline(snow, AuditLog(audit_p), dlq_p, azure_enrich=sim.enrich_azure)
    pipe.start()
    log(f"[1/6] mock ServiceNow up at {url}")

    # Initial estate: build truth, seed pre-existing Discovery CIs, THEN stream the initial load.
    seed_events = sim.seed()
    disc = sim.discovery_items(0.15)
    snow.ire_batch(disc, "ServiceNowDiscovery")
    log(f"[2/6] estate={size} resources across aws/azure/gcp; {len(disc)} legacy Discovery CIs pre-seeded")
    for e in chaos.apply(seed_events): pipe.ingest(e)
    pipe.wait_idle()

    log(f"[3/6] streaming {rounds} change events (dup/drop/reorder/garbage injected)"
        + (", with a ServiceNow outage mid-run" if outage else ""))
    chunk, n_chunks = 20, max(1, rounds // 20)
    for c in range(n_chunks):
        if outage and c == int(n_chunks * 0.4):
            pipe.wait_idle(); srv.outage = True
        if outage and c == int(n_chunks * 0.55):
            pipe.wait_idle(); srv.outage = False
        evs = [e for _ in range(chunk) for e in sim.mutate()]
        for e in chaos.apply(evs): pipe.ingest(e)
    pipe.wait_idle()
    srv.outage = False
    n = pipe.replay_dlq(); pipe.wait_idle()
    log(f"[4/6] outage over; replayed {n} DLQ entries")

    truth = sim.snapshot()
    before = measure(snow, truth)
    log(f"[5/6] accuracy from stream alone: {before['accuracy']}%  (missing={before['missing']} drift={before['drift']} zombies={before['zombies']})")
    recon = reconcile(snow, truth)
    after = measure(snow, sim.snapshot())
    log(f"      after reconciliation:       {after['accuracy']}%  (created={recon['created']} repaired={recon['repaired_drift']} retired={recon['retired_zombies']})")
    pipe.stop()

    with open(dlq_p) as f:
        dlq_stranded = sum(1 for l in f if l.strip() and json.loads(l)["kind"] == "snow_unavailable")
    ok, entries, bad = verify(audit_p)
    run = dict(cmdb=snow.list_cis(), lags=pipe.lags, acc_before=before, acc_after=after, recon=recon, stats=pipe.stats,
               chaos=chaos.counts, baseline_hours=baseline_hours, snow_requests=dict(srv.requests), retries=snow.retries,
               audit={"ok": ok, "entries": entries, "bad_seq": bad}, discovery_seeded=len(disc), dlq_stranded=dlq_stranded)
    m = build(run)
    with open(f"{out_dir}/report.json", "w") as f: json.dump(m, f, indent=2)
    with open(f"{out_dir}/report.html", "w") as f: f.write(render_html(m))
    m["_dup_check"] = _dup_check(run["cmdb"])
    srv.stop()
    log(f"[6/6] report -> {out_dir}/report.html | p95 event->CMDB {m['freshness_ms']['p95']} ms | audit chain ok={ok} ({entries} entries)")
    return m


def _dup_check(cis):
    """Invariant: no two live CIs may share a correlation_id, and no cloud VM may duplicate a Discovery CI."""
    seen, dups = {}, 0
    for c in cis:
        k = (c["sys_class_name"], (c.get("correlation_id") or "").lower())
        if k[1]:
            dups += k in seen; seen[k] = 1
    names = {}
    for c in cis:
        if c["sys_class_name"] == "cmdb_ci_vm_instance" and c.get("ip_address"):
            key = (c["name"].lower(), c["ip_address"])
            dups += key in names; names[key] = 1
    return dups
