# cmdb-stream-sync

**Multicloud CMDB sync with ServiceNow via event streams** — AWS, Azure and GCP resource changes become
normalized events, flow through a partitioned, idempotent pipeline into ServiceNow's Identification &
Reconciliation Engine (IRE), and are proven correct by a continuous reconciliation loop.

Runs live with **zero dependencies** (Python 3.10+ stdlib). One command gives you a working ServiceNow-compatible
endpoint, three simulated clouds emitting *real native event shapes*, injected failure, and an executive report.

```bash
make demo          # full live run -> out/report.html
make test          # 10 tests incl. a hostile end-to-end run
```

## The problem (why executives care)

| Pain | Consequence | What this repo does |
|---|---|---|
| Scheduled discovery leaves the CMDB hours/days stale | Incident, change-risk and vuln-prioritization decisions use wrong data | Event-driven updates, measured end-to-end (ms) |
| Three clouds, three identity schemes | Duplicate and ghost CIs, broken service maps | One canonical schema; IRE identification by cloud ID; **adopts** legacy Discovery CIs instead of duplicating |
| Unowned / sensitive / public assets invisible | Breach exposure, failed audits | Owner + data-classification + exposure carried into CMDB; toxic-combination report |
| Events are lost, duplicated, reordered, and ServiceNow has outages | Silent drift | Idempotency, timestamp precedence, DLQ + replay, and a reconciliation loop that **proves** convergence |
| Auditors ask "who changed the record of record?" | Findings under SOX/PCI/FedRAMP/DORA | Hash-chained, tamper-evident write log |

## Architecture

```mermaid
flowchart LR
  subgraph AWS
    A1[CloudTrail + AWS Config] --> A2[EventBridge rule]
  end
  subgraph Azure
    Z1[Event Grid system topic] --> Z2[Event Hub]
    Z3[(Resource Graph)] -.enrich tags/state.-> N
  end
  subgraph GCP
    G1[Cloud Asset Inventory feed] --> G2[Pub/Sub]
  end
  A2 --> N
  Z2 --> N
  G2 --> N
  N[Edge normalizers<br/>native → canonical schema] -->|malformed| D[(DLQ)]
  N -->|unsupported| X[ignored + counted]
  N --> P[Partitioned stream<br/>key = hash resource id]
  P --> C[Consumers<br/>dedupe · coalesce · batch]
  C -->|IRE payload<br/>retry+backoff| S[ServiceNow IRE<br/>/api/now/identifyreconcile]
  C -->|snow down| D
  D -.replay.-> P
  S --> CMDB[(CMDB)]
  C --> AU[(Hash-chained audit log)]
  R[Reconciler<br/>truth vs CMDB] --> S
  CMDB --> R
  CMDB --> REP[Exec report]
```

## One event, end to end

```mermaid
sequenceDiagram
  participant Cloud
  participant Norm as Normalizer
  participant Bus as Partition
  participant Con as Consumer
  participant IRE as ServiceNow IRE
  participant Aud as Audit log
  Cloud->>Norm: native event (ARN / Azure ID / GCP asset)
  Norm->>Norm: validate, map type, lowercase Azure IDs
  alt Azure
    Norm->>Cloud: Resource Graph enrich (tags, state)
  end
  Norm->>Bus: CanonicalEvent (partition = hash(resource id))
  Bus->>Con: batch ≤50
  Con->>Con: drop seen event_id, coalesce per resource
  Con->>IRE: POST items (data_source=CloudStream)
  IRE->>IRE: identify: correlation_id, else name+ip
  IRE->>IRE: reconcile: skip if older than last write
  IRE-->>Con: INSERT / UPDATE / NO_CHANGE / SKIPPED_STALE
  Con->>Aud: append batch digest (prev-hash chained)
```

## Failure handling (the part that matters in production)

```mermaid
flowchart TD
  E[Event arrives] --> V{Valid?}
  V -- no --> DLQ1[DLQ: normalization]
  V -- well-formed but unmodelled --> IGN[Ignore + count]
  V -- yes --> DUP{event_id seen?}
  DUP -- yes --> DROP[Drop duplicate]
  DUP -- no --> CO[Coalesce per resource]
  CO --> POST[POST to ServiceNow]
  POST --> OK{2xx?}
  OK -- 429/5xx/timeout --> RT[Exponential backoff + jitter, honour Retry-After]
  RT --> EX{Retries exhausted?}
  EX -- no --> POST
  EX -- yes --> DLQ2[DLQ: snow_unavailable]
  OK -- yes --> ST{IRE result}
  ST -- older than stored --> SK[SKIPPED_STALE: out-of-order protected]
  ST -- ok --> W[INSERT/UPDATE + audit entry]
  DLQ2 --> RP[Replay when healthy]
  RP --> POST
  LOSS[Dropped events: no signal at all] --> REC[Reconciliation loop finds & fixes]
```

## Identity: the duplicate-CI problem

```mermaid
flowchart LR
  EV[Cloud event<br/>name=risk-vm-0042<br/>ip=10.4.7.9<br/>id=arn:...] --> Q1{correlation_id<br/>match?}
  Q1 -- yes --> UPD[Update CI]
  Q1 -- no --> Q2{name + ip match<br/>legacy Discovery CI?}
  Q2 -- yes --> ADOPT[ADOPT: stamp cloud id<br/>on existing CI → no duplicate]
  Q2 -- no --> INS[Insert new CI]
  EV -. delete event .-> RET[Set install_status=Retired<br/>never hard-delete]
```

## Reconciliation loop

```mermaid
flowchart LR
  T[Cloud truth<br/>Resource Graph / CAI export / Config aggregator] --> DF{diff}
  M[(CMDB cloud CIs)] --> DF
  DF -->|in cloud, not in CMDB| MI[Create]
  DF -->|state / owner / class / exposure differ| DR[Repair drift]
  DF -->|in CMDB, gone from cloud| ZO[Retire zombie]
  MI & DR & ZO --> IRE[IRE, same source,<br/>newest timestamp wins]
```

## Trust boundaries (banks, federal, parastatals)

```mermaid
flowchart LR
  subgraph Cloud accounts - read-only roles
    C1[AWS org] 
    C2[Azure tenant]
    C3[GCP org]
  end
  subgraph Private integration zone
    PL[PrivateLink / Private Endpoints / PSC] --> W[Pipeline workers<br/>no inbound internet]
    KMS[KMS/HSM keys] -.encrypt DLQ + audit.-> W
    W --> VAULT[Secrets manager<br/>OAuth client, rotated]
  end
  C1 & C2 & C3 --> PL
  W -->|mTLS, OAuth| SN[ServiceNow<br/>MID Server or private link]
  W --> SIEM[SIEM: audit chain anchors]
```

## Layout

```
src/cmdbsync/
  schema.py        canonical event + ServiceNow class/field mapping
  normalizers.py   AWS Config / Azure Event Grid / GCP Asset feed -> canonical
  simulator.py     3-cloud estate emitting native events + Chaos (dup/drop/reorder/garbage)
  mock_snow.py     ServiceNow-compatible IRE + Table API + failure injection
  servicenow.py    client: retries, backoff, Retry-After, paging  (works on a real instance)
  pipeline.py      partitioned consumers, idempotency, coalescing, DLQ + replay, audit
  reconcile.py     truth-vs-CMDB diff and repair
  audit.py         SHA-256 hash-chained write log
  report.py        executive HTML/JSON
deploy/terraform/  EventBridge, Event Grid, Cloud Asset feed (unvalidated templates, see below)
docs/              EXEC_BRIEF, COMPLIANCE, SERVICENOW_SETUP
```

## Run against a real ServiceNow instance

```bash
export SNOW_INSTANCE=https://<your-pdi>.service-now.com SNOW_USER=... SNOW_PASSWORD=...
```
Then construct `SnowClient.from_env()` instead of the mock (see `demo.py`). Create the `u_*` fields first:
`docs/SERVICENOW_SETUP.md`. A free Personal Developer Instance is enough.

## Honest limits

* The mock **models** IRE behaviour (identification, adoption, per-source timestamp precedence); it is not ServiceNow.
  Real IRE is configured with identifier rules and reconciliation rules; the payload shape here follows the documented endpoint.
* Terraform templates were written without a cloud account and **have not been applied or validated**.
* Baseline "scheduled discovery" staleness is an *assumption* (`--baseline-hours`), everything else in the report is measured.
* Not production-hardened: single process, in-memory partitions. In production replace the in-process partitions with
  Kafka/Event Hubs/Pub/Sub consumers; the consumer logic (idempotency, coalescing, DLQ) carries over unchanged.
* Tamper-evidence of the audit chain requires anchoring the latest hash externally (SIEM/WORM store).
