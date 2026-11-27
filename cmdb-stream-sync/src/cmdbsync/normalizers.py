"""Per-cloud normalizers: raw native event -> CanonicalEvent.

Real-world gotchas handled here:
  * AWS Config gives full resource state; CloudTrail alone would not.
  * Azure Event Grid events carry NO tags/state -> needs enrichment (Resource Graph).
  * Azure resource IDs are case-insensitive -> lower-cased to be a stable key.
  * GCP labels are the tag equivalent; TERMINATED means stopped, not deleted.
"""
from __future__ import annotations
import hashlib
import re
from datetime import datetime
from .schema import CanonicalEvent


class NormalizationError(Exception):
    """Malformed event -> goes to the DLQ for human review."""


class UnsupportedEvent(NormalizationError):
    """Well-formed but not something we model (e.g. VM extension). Ignored, not DLQ'd."""


def parse_ts(s: str) -> float:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception as e:  # noqa
        raise NormalizationError(f"bad timestamp {s!r}") from e


AWS_TYPES = {
    "AWS::EC2::Instance": "vm", "AWS::S3::Bucket": "bucket", "AWS::RDS::DBInstance": "database",
    "AWS::EKS::Cluster": "k8s_cluster", "AWS::ElasticLoadBalancingV2::LoadBalancer": "load_balancer",
}
AZURE_TYPES = {
    "microsoft.compute/virtualmachines": "vm", "microsoft.storage/storageaccounts": "bucket",
    "microsoft.sql/servers": "database", "microsoft.containerservice/managedclusters": "k8s_cluster",
    "microsoft.network/loadbalancers": "load_balancer",
}
GCP_TYPES = {
    "compute.googleapis.com/Instance": "vm", "storage.googleapis.com/Bucket": "bucket",
    "sqladmin.googleapis.com/Instance": "database", "container.googleapis.com/Cluster": "k8s_cluster",
    "compute.googleapis.com/ForwardingRule": "load_balancer",
}


def normalize_aws(raw: dict) -> CanonicalEvent:
    try:
        ci = raw["detail"]["configurationItem"]
        rtype = AWS_TYPES.get(ci["resourceType"])
        if not rtype:
            raise UnsupportedEvent(ci["resourceType"])
        cfg = ci.get("configuration") or {}
        status = ci["configurationItemStatus"]
        raw_state = (cfg.get("state") or {}).get("name", "running")
        if status in ("ResourceDeleted", "ResourceDeletedNotRecorded") or raw_state == "terminated":
            state = "deleted"
        else:
            state = "stopped" if raw_state == "stopped" else "running"
        tags = dict(ci.get("tags") or {})
        return CanonicalEvent(
            event_id=raw["id"], cloud="aws", account=raw["account"], region=ci.get("awsRegion", raw.get("region", "")),
            resource_type=rtype, native_id=ci["ARN"], name=tags.get("Name") or ci["resourceId"],
            state=state, event_time=parse_ts(ci["configurationItemCaptureTime"]), tags=tags,
            attributes={"private_ip": cfg.get("privateIpAddress"), "public_access": bool(cfg.get("publicAccess"))},
        )
    except (KeyError, TypeError) as e:
        raise NormalizationError(f"aws: missing field {e}") from e


def normalize_azure(raw: dict, enrich=None) -> CanonicalEvent:
    try:
        subject = raw["subject"]
        parts = subject.split("/")
        low = [p.lower() for p in parts]
        i = low.index("providers")
        if len(parts) != i + 4:               # child resource (extensions, nics...) -> ignore
            raise UnsupportedEvent(subject)
        rtype = AZURE_TYPES.get(f"{low[i+1]}/{low[i+2]}")
        if not rtype:
            raise UnsupportedEvent(subject)
        rid = subject.lower()
        sub = parts[2]
        ts = parse_ts(raw["eventTime"])
        if raw["eventType"].endswith("ResourceDeleteSuccess"):
            return CanonicalEvent(raw["id"], "azure", sub, "", rtype, rid, parts[i + 3], "deleted", ts)
        if not raw["eventType"].endswith("ResourceWriteSuccess"):
            raise UnsupportedEvent(raw["eventType"])
        meta = enrich(rid) if enrich else None   # Event Grid has no tags/state: ask Resource Graph
        if meta is None:
            raise NormalizationError(f"azure: enrichment miss for {rid}")
        return CanonicalEvent(raw["id"], "azure", sub, meta["region"], rtype, rid, meta["name"],
                              meta["state"], ts, dict(meta["tags"]), dict(meta["attributes"]))
    except (KeyError, ValueError, IndexError, TypeError) as e:
        raise NormalizationError(f"azure: bad event {e!r}") from e


def normalize_gcp(raw: dict) -> CanonicalEvent:
    try:
        a = raw["asset"]
        rtype = GCP_TYPES.get(a["assetType"])
        if not rtype:
            raise UnsupportedEvent(a["assetType"])
        data = (a.get("resource") or {}).get("data") or {}
        m = re.search(r"projects/([^/]+)", a["name"])
        project = m.group(1) if m else "unknown"
        loc = (data.get("zone") or data.get("region") or "").rsplit("/", 1)[-1]
        status = data.get("status", "RUNNING")
        state = "deleted" if raw.get("deleted") else ("stopped" if status in ("TERMINATED", "STOPPING", "SUSPENDED") else "running")
        nics = data.get("networkInterfaces") or [{}]
        eid = raw.get("messageId") or hashlib.sha1((a["name"] + raw["window"]["startTime"]).encode()).hexdigest()
        return CanonicalEvent(
            event_id=eid, cloud="gcp", account=project, region=loc, resource_type=rtype, native_id=a["name"],
            name=data.get("name") or a["name"].rsplit("/", 1)[-1], state=state,
            event_time=parse_ts(raw["window"]["startTime"]), tags=dict(data.get("labels") or {}),
            attributes={"private_ip": nics[0].get("networkIP"), "public_access": bool(data.get("publicAccess"))},
        )
    except (KeyError, TypeError) as e:
        raise NormalizationError(f"gcp: missing field {e}") from e


def normalize(raw: dict, azure_enrich=None) -> CanonicalEvent:
    if not isinstance(raw, dict):
        raise NormalizationError("not an object")
    if raw.get("source") == "aws.config" and "detail" in raw:
        return normalize_aws(raw)
    if "eventType" in raw and "subject" in raw:
        return normalize_azure(raw, azure_enrich)
    if "asset" in raw:
        return normalize_gcp(raw)
    raise NormalizationError("unrecognized event shape")
