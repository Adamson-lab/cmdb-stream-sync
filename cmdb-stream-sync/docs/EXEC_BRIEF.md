# Executive brief: a CMDB you can defend to a regulator

**Decision supported:** fund event-driven CMDB synchronization across AWS, Azure and GCP.

**Problem.** Change, incident, vulnerability and resilience programmes all trust the CMDB. Scheduled discovery means
that trust is placed in data that is hours to days old, duplicated across clouds, and missing owners.

**What the live demo shows (see `out/report.html` after `make demo`):**
1. *Freshness:* event → CMDB in tens/hundreds of ms vs. a discovery cycle measured in hours.
2. *Correctness under failure:* with 5% duplicate, 3% dropped, shuffled, malformed events and a ServiceNow outage,
   the stream alone lands ~97–98% accurate; the reconciliation loop closes the remainder to 100% and the run asserts it.
3. *No duplicate CIs:* legacy Discovery records are adopted, not cloned (invariant tested).
4. *Risk visibility:* sensitive assets with no accountable owner; public buckets holding confidential/restricted data.
5. *Evidence:* hash-chained write log; any edit to history is detected.

**KPIs to adopt:** CMDB accuracy % (truth vs record), event→CMDB p95, % cloud CIs with named owner,
duplicate-CI rate, DLQ depth/age, reconciliation drift count per day, mean time to detect unowned sensitive asset.

**Risks & asks:** read-only cloud roles in each org; private connectivity to ServiceNow; ServiceNow IRE rules and
custom fields (or native cloud fields) agreed with the CMDB owner; an accountable owner-tag policy (the technology
surfaces the gap, only policy closes it).
