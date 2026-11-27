"""Canonical, cloud-neutral resource event. Every cloud is normalized into this."""
from __future__ import annotations
from dataclasses import dataclass, field, asdict
import json

SNOW_CLASS = {
    "vm": "cmdb_ci_vm_instance",
    "bucket": "cmdb_ci_cloud_storage_account",
    "database": "cmdb_ci_cloud_database",
    "k8s_cluster": "cmdb_ci_kubernetes_cluster",
    "load_balancer": "cmdb_ci_cloud_load_balancer",
}
CLASSIFICATIONS = ("public", "internal", "confidential", "restricted")
SENSITIVE = ("confidential", "restricted")


@dataclass
class CanonicalEvent:
    event_id: str
    cloud: str
    account: str
    region: str
    resource_type: str
    native_id: str          # ARN / Azure resource id / GCP full resource name
    name: str
    state: str              # running | stopped | deleted
    event_time: float       # epoch seconds, from the SOURCE cloud (not ingest time)
    tags: dict = field(default_factory=dict)
    attributes: dict = field(default_factory=dict)
    source: str = "stream"  # stream | reconcile

    @property
    def deleted(self) -> bool:
        return self.state == "deleted"

    @property
    def owner(self):
        return self.tags.get("owner") or ""

    @property
    def classification(self) -> str:
        return self.tags.get("data-classification", "unclassified")

    @property
    def ci_class(self) -> str:
        return SNOW_CLASS[self.resource_type]

    def to_dict(self) -> dict:
        return asdict(self)

    def to_ire_item(self) -> dict:
        """Shape accepted by ServiceNow's /api/now/identifyreconcile payload."""
        install, oper = {"running": ("1", "1"), "stopped": ("1", "2"), "deleted": ("7", "2")}[self.state]
        values = {
            "name": self.name,
            "correlation_id": self.native_id,
            "install_status": install,
            "operational_status": oper,
            "u_cloud_provider": self.cloud,
            "u_cloud_account": self.account,
            "u_region": self.region,
            "u_cloud_state": self.state,
            "u_owner_team": self.owner,
            "u_data_classification": self.classification,
            "u_public_access": "true" if self.attributes.get("public_access") else "false",
            "u_tags": json.dumps(self.tags, sort_keys=True),
            "u_source_event_time": repr(self.event_time),
            "u_source_event_id": self.event_id,
            "u_ingest_path": self.source,
        }
        if self.attributes.get("private_ip"):
            values["ip_address"] = self.attributes["private_ip"]
        return {"className": self.ci_class, "values": values}
