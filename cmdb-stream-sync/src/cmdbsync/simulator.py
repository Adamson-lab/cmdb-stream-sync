"""A three-cloud estate simulator that emits events in each cloud's REAL native shape,
then abuses them the way production does: duplicates, drops, reordering, garbage, noise."""
from __future__ import annotations
import copy
import random
import time
import uuid
from datetime import datetime, timezone
from .schema import CanonicalEvent, CLASSIFICATIONS

TEAMS = ["payments", "treasury", "risk", "claims", "citizen-portal", "fraud", "data-platform", "core-banking"]
ACCOUNTS = {"aws": ["111122223333", "444455556666"], "azure": ["sub-9c1f-prod", "sub-2ab7-data"],
            "gcp": ["fin-prod-4471", "fin-data-9902"]}
REGIONS = {"aws": ["us-east-1", "eu-west-1"], "azure": ["eastus", "westeurope"], "gcp": ["us-central1", "europe-west1"]}
RTYPES = ["vm", "vm", "vm", "bucket", "database", "k8s_cluster", "load_balancer"]
AWS_RT = {"vm": "AWS::EC2::Instance", "bucket": "AWS::S3::Bucket", "database": "AWS::RDS::DBInstance",
          "k8s_cluster": "AWS::EKS::Cluster", "load_balancer": "AWS::ElasticLoadBalancingV2::LoadBalancer"}
AZ_PROV = {"vm": "Microsoft.Compute/virtualMachines", "bucket": "Microsoft.Storage/storageAccounts",
           "database": "Microsoft.Sql/servers", "k8s_cluster": "Microsoft.ContainerService/managedClusters",
           "load_balancer": "Microsoft.Network/loadBalancers"}
GCP_AT = {"vm": "compute.googleapis.com/Instance", "bucket": "storage.googleapis.com/Bucket",
          "database": "sqladmin.googleapis.com/Instance", "k8s_cluster": "container.googleapis.com/Cluster",
          "load_balancer": "compute.googleapis.com/ForwardingRule"}


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


class CloudSim:
    def __init__(self, seed: int = 7, size: int = 300):
        self.rng = random.Random(seed)
        self.size = size
        self.truth: dict[str, dict] = {}     # lower(native_id) -> resource
        self.counter = 0
        self._ips = set()

    # ---------- resource factory ----------
    def _ip(self):
        while True:
            ip = f"10.{self.rng.randint(0,255)}.{self.rng.randint(0,255)}.{self.rng.randint(1,254)}"
            if ip not in self._ips:
                self._ips.add(ip)
                return ip

    def _native_id(self, cloud, rtype, acct, region, name):
        h = f"{self.rng.getrandbits(40):010x}"
        if cloud == "aws":
            return {"vm": f"arn:aws:ec2:{region}:{acct}:instance/i-{h}", "bucket": f"arn:aws:s3:::{name}",
                    "database": f"arn:aws:rds:{region}:{acct}:db:{name}",
                    "k8s_cluster": f"arn:aws:eks:{region}:{acct}:cluster/{name}",
                    "load_balancer": f"arn:aws:elasticloadbalancing:{region}:{acct}:loadbalancer/app/{name}/{h}"}[rtype]
        if cloud == "azure":
            return f"/subscriptions/{acct}/resourceGroups/rg-{name.split('-')[0]}/providers/{AZ_PROV[rtype]}/{name}"
        zone = region + "-a"
        return {"vm": f"//compute.googleapis.com/projects/{acct}/zones/{zone}/instances/{name}",
                "bucket": f"//storage.googleapis.com/projects/_/buckets/{name}",
                "database": f"//sqladmin.googleapis.com/projects/{acct}/instances/{name}",
                "k8s_cluster": f"//container.googleapis.com/projects/{acct}/locations/{zone}/clusters/{name}",
                "load_balancer": f"//compute.googleapis.com/projects/{acct}/regions/{region}/forwardingRules/{name}"}[rtype]

    def _make(self):
        r = self.rng
        cloud = r.choices(["aws", "azure", "gcp"], [45, 30, 25])[0]
        rtype = r.choice(RTYPES)
        team = r.choice(TEAMS)
        self.counter += 1
        acct, region = r.choice(ACCOUNTS[cloud]), r.choice(REGIONS[cloud])
        name = f"{team}-{rtype.replace('_', '')}-{self.counter:04d}"
        tags = {"env": r.choice(["prod", "prod", "dev", "uat"]), "cost-center": f"cc-{r.randint(1000, 9999)}",
                "data-classification": r.choices(CLASSIFICATIONS, [10, 45, 30, 15])[0]}
        if r.random() < 0.85:
            tags["owner"] = team                       # ~15% are unowned "shadow IT"
        attrs = {"public_access": rtype == "bucket" and r.random() < 0.08}
        if rtype == "vm":
            attrs["private_ip"] = self._ip()
        res = dict(cloud=cloud, account=acct, region=region, rtype=rtype, name=name, state="running",
                   tags=tags, attributes=attrs, native_id=self._native_id(cloud, rtype, acct, region, name))
        return res

    # ---------- native event builders ----------
    def _raw(self, res, deleted=False):
        ts = time.time()
        c = res["cloud"]
        if c == "aws":
            nid = res["native_id"]
            return {"version": "0", "id": str(uuid.UUID(int=self.rng.getrandbits(128))), "detail-type": "Config Configuration Item Change",
                    "source": "aws.config", "account": res["account"], "time": iso(ts), "region": res["region"],
                    "detail": {"configurationItem": {
                        "configurationItemCaptureTime": iso(ts),
                        "configurationItemStatus": "ResourceDeleted" if deleted else "OK",
                        "resourceType": AWS_RT[res["rtype"]], "resourceId": nid.rsplit("/", 1)[-1], "ARN": nid,
                        "awsRegion": res["region"], "tags": {**res["tags"], "Name": res["name"]},
                        "configuration": {"state": {"name": "terminated" if deleted else res["state"]},
                                          "privateIpAddress": res["attributes"].get("private_ip"),
                                          "publicAccess": res["attributes"].get("public_access", False)}}}}
        if c == "azure":
            return {"id": str(uuid.UUID(int=self.rng.getrandbits(128))), "topic": f"/subscriptions/{res['account']}",
                    "subject": res["native_id"],
                    "eventType": "Microsoft.Resources.ResourceDeleteSuccess" if deleted else "Microsoft.Resources.ResourceWriteSuccess",
                    "eventTime": iso(ts), "data": {"subscriptionId": res["account"], "status": "Succeeded"},
                    "dataVersion": "2", "metadataVersion": "1"}
        data = {"name": res["name"], "labels": dict(res["tags"]),
                "status": "TERMINATED" if res["state"] == "stopped" else "RUNNING",
                "zone": f"https://www.googleapis.com/compute/v1/projects/{res['account']}/zones/{res['region']}-a",
                "publicAccess": res["attributes"].get("public_access", False)}
        if res["attributes"].get("private_ip"):
            data["networkInterfaces"] = [{"networkIP": res["attributes"]["private_ip"]}]
        return {"asset": {"name": res["native_id"], "assetType": GCP_AT[res["rtype"]], "resource": {"data": data}},
                "window": {"startTime": iso(ts)}, "deleted": deleted, "messageId": str(uuid.UUID(int=self.rng.getrandbits(128)))}

    def enrich_azure(self, rid):
        """Stand-in for an Azure Resource Graph query (eventually consistent -> current truth)."""
        r = self.truth.get(rid.lower())
        if not r:
            return None
        return {"name": r["name"], "region": r["region"], "state": r["state"], "tags": r["tags"], "attributes": r["attributes"]}

    # ---------- lifecycle ----------
    def seed(self):
        evs = []
        for _ in range(self.size):
            r = self._make()
            self.truth[r["native_id"].lower()] = r
            evs.append(self._raw(r))
        return evs

    def mutate(self):
        r = self.rng
        op = r.choices(["tag", "power", "create", "delete", "expose"], [25, 30, 20, 15, 10])[0]
        active = list(self.truth.values())
        if op == "create" or not active:
            res = self._make()
            self.truth[res["native_id"].lower()] = res
            return [self._raw(res)]
        res = r.choice(active)
        if op == "delete":
            del self.truth[res["native_id"].lower()]
            return [self._raw(res, deleted=True)]
        if op == "power" and res["rtype"] == "vm":
            res["state"] = "stopped" if res["state"] == "running" else "running"
        elif op == "expose" and res["rtype"] == "bucket":
            res["attributes"]["public_access"] = not res["attributes"]["public_access"]
        else:
            res["tags"]["data-classification"] = r.choice(CLASSIFICATIONS)
            if r.random() < 0.3:
                res["tags"].pop("owner", None)
            elif "owner" not in res["tags"]:
                res["tags"]["owner"] = r.choice(TEAMS)
        return [self._raw(res)]

    def snapshot(self):
        """Ground truth as canonical events (what Resource Graph / CAI export / Config aggregator would return)."""
        now = time.time()
        return [CanonicalEvent(f"recon-{uuid.uuid4().hex[:12]}", r["cloud"], r["account"], r["region"], r["rtype"],
                               r["native_id"], r["name"], r["state"], now, dict(r["tags"]), dict(r["attributes"]), "reconcile")
                for r in self.truth.values()]

    def discovery_items(self, fraction=0.15):
        """Pre-existing records from classic agent/credentialed Discovery. These must be ADOPTED, not duplicated."""
        items = []
        for r in self.truth.values():
            if r["rtype"] == "vm" and self.rng.random() < fraction:
                items.append({"className": "cmdb_ci_vm_instance", "values": {
                    "name": r["name"], "ip_address": r["attributes"]["private_ip"], "u_discovery_os": "RHEL 9",
                    "install_status": "1", "u_ingest_path": "discovery", "u_source_event_time": repr(time.time() - 86400)}})
        return items


class Chaos:
    """Production is hostile. This makes the demo hostile too."""
    def __init__(self, seed=13, dup=0.05, drop=0.03, malformed=0.01, noise=0.03, reorder=8):
        self.rng = random.Random(seed)
        self.dup, self.drop, self.malformed, self.noise, self.reorder = dup, drop, malformed, noise, reorder
        self.counts = {"dropped": 0, "duplicated": 0, "malformed": 0, "noise": 0}

    def _mangle(self, e):
        e = copy.deepcopy(e)
        for k in ("detail", "subject", "asset"):
            if k in e:
                del e[k]
                return e
        return {"garbage": True}

    def apply(self, events):
        out = []
        for e in events:
            if self.rng.random() < self.drop:
                self.counts["dropped"] += 1
                continue
            out.append(e)
            if self.rng.random() < self.dup:
                out.append(copy.deepcopy(e)); self.counts["duplicated"] += 1
            if self.rng.random() < self.malformed:
                out.append(self._mangle(e)); self.counts["malformed"] += 1
            if self.rng.random() < self.noise:
                out.append({"id": str(uuid.uuid4()), "eventType": "Microsoft.Resources.ResourceWriteSuccess",
                            "subject": "/subscriptions/x/resourceGroups/rg/providers/Microsoft.Compute/virtualMachines/v/extensions/e",
                            "eventTime": iso(time.time())}); self.counts["noise"] += 1
        for i in range(0, len(out), self.reorder):
            chunk = out[i:i + self.reorder]
            self.rng.shuffle(chunk)
            out[i:i + self.reorder] = chunk
        return out
