# Control mapping (supporting evidence, not a compliance claim)

| Control area | How this design supports it |
|---|---|
| NIST SP 800-53 CM-8 System Component Inventory (FedRAMP, FISMA) | Automated, near-real-time inventory with reconciliation proof of accuracy |
| NIST AU-2/AU-9/AU-10 | Every CMDB write batch logged; hash chain gives tamper evidence; anchor head hash to WORM/SIEM for AU-9 |
| CISA BOD 23-01 (asset visibility) | Continuous asset discovery signal from cloud control planes |
| PCI DSS inventory of in-scope components | Classification + owner + exposure attributes on each CI |
| SOX ITGC change/record integrity | Retire-never-delete, immutable audit trail |
| EU DORA ICT asset identification | Cross-cloud register with owner and criticality-ready attributes |

Deployment requirements the code does not enforce for you: least-privilege read-only roles, private endpoints,
KMS-encrypted DLQ/audit storage, OAuth client-credential rotation, retention policy for the audit log.
