# ServiceNow setup

Custom fields (prefix `u_`) on `cmdb_ci` (or map to your native cloud fields): `u_cloud_provider`, `u_cloud_account`,
`u_region`, `u_cloud_state`, `u_owner_team`, `u_data_classification`, `u_public_access`, `u_tags`,
`u_source_event_time`, `u_source_event_id`, `u_ingest_path`, `u_discovery_os`.

IRE configuration: data source `CloudStream` (and `ServiceNowDiscovery`); identifier rule per class with
`correlation_id` as the primary identifier and `name`+`ip_address` as a secondary rule for VMs; reconciliation rule
making `CloudStream` authoritative for state/owner/classification/exposure and Discovery authoritative for OS.
Integration user: dedicated, least privilege, OAuth client-credentials in production.
