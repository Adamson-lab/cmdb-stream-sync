"""Safety net: compare cloud ground truth (Resource Graph / Cloud Asset export / Config aggregator) to the CMDB.
Streams are fast but lossy-by-nature; reconciliation is what makes the CMDB *provably* correct."""
from __future__ import annotations
import time
from .schema import CanonicalEvent

FIELDS = ("u_cloud_state", "u_owner_team", "u_data_classification", "u_public_access")


def active(ci):
    return ci.get("install_status") != "7"


def diff(cmdb, truth):
    by_corr = {c["correlation_id"].lower(): c for c in cmdb if c.get("correlation_id") and c.get("u_cloud_provider")}
    tmap = {e.native_id.lower(): e for e in truth}
    missing, drift, zombies = [], [], []
    for k, e in tmap.items():
        ci = by_corr.get(k)
        if ci is None:
            missing.append(e)
            continue
        want = e.to_ire_item()["values"]
        if any(str(ci.get(f, "")) != str(want[f]) for f in FIELDS):
            drift.append(e)
    for k, ci in by_corr.items():
        if k not in tmap and active(ci):
            zombies.append(ci)
    return missing, drift, zombies


def measure(snow, truth):
    missing, drift, zombies = diff(snow.list_cis(), truth)
    bad = len(missing) + len(drift)
    return {"truth_total": len(truth), "missing": len(missing), "drift": len(drift), "zombies": len(zombies),
            "accuracy": round(100.0 * (len(truth) - bad) / max(1, len(truth)), 2)}


def reconcile(snow, truth, data_source="CloudStream"):
    missing, drift, zombies = diff(snow.list_cis(), truth)
    now = time.time()
    items = [e.to_ire_item() for e in missing + drift]
    for ci in zombies:   # retire, never delete: preserves audit history & relationships
        items.append({"className": ci["sys_class_name"], "values": {
            "name": ci.get("name"), "correlation_id": ci["correlation_id"], "install_status": "7",
            "operational_status": "2", "u_cloud_state": "deleted", "u_source_event_time": repr(now),
            "u_ingest_path": "reconcile"}})
    for i in range(0, len(items), 100):
        snow.ire_batch(items[i:i + 100], data_source)
    return {"created": len(missing), "repaired_drift": len(drift), "retired_zombies": len(zombies)}
