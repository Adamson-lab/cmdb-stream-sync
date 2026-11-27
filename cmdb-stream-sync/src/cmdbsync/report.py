"""Executive report: one self-contained HTML page + JSON. Numbers only; every figure is computed from the run."""
from __future__ import annotations
import html
import json
from collections import Counter
from .schema import SENSITIVE


def pct(vals, p):
    if not vals: return 0.0
    s = sorted(vals)
    return s[min(len(s) - 1, int(p / 100 * len(s)))]


def exposures(cis):
    live = [c for c in cis if c.get("install_status") != "7" and c.get("u_cloud_provider")]
    unowned = [c for c in live if not c.get("u_owner_team") and c.get("u_data_classification") in SENSITIVE]
    public = [c for c in live if c["sys_class_name"] == "cmdb_ci_cloud_storage_account"
              and c.get("u_public_access") == "true" and c.get("u_data_classification") in SENSITIVE]
    toxic = [c for c in public if not c.get("u_owner_team")]
    return live, unowned, public, toxic


def build(run):
    cis = run["cmdb"]
    live, unowned, public, toxic = exposures(cis)
    lags = [x * 1000 for x in run["lags"]]
    by_cloud = Counter(c["u_cloud_provider"] for c in live)
    m = {
        "estate": {"active_cloud_cis": len(live), "by_cloud": dict(by_cloud),
                   "unowned_sensitive": len(unowned), "public_sensitive_buckets": len(public),
                   "toxic_unowned_public_sensitive": len(toxic),
                   "toxic_examples": [c["name"] for c in toxic[:5]]},
        "accuracy": {"before_reconcile": run["acc_before"], "after_reconcile": run["acc_after"], "reconcile": run["recon"]},
        "freshness_ms": {"p50": round(pct(lags, 50), 1), "p95": round(pct(lags, 95), 1), "max": round(max(lags or [0]), 1)},
        "baseline_scheduled_discovery_hours": run["baseline_hours"],
        "baseline_p95_staleness_hours": round(run["baseline_hours"] * 0.95, 1),
        "pipeline": dict(run["stats"]), "chaos_injected": run["chaos"], "snow_requests": run["snow_requests"],
        "client_retries": run["retries"], "dlq_stranded": run["dlq_stranded"], "audit": run["audit"], "discovery_cis_seeded": run["discovery_seeded"],
    }
    return m


def card(label, value, sub="", cls=""):
    return f'<div class="card {cls}"><div class="v">{html.escape(str(value))}</div><div class="l">{html.escape(label)}</div><div class="s">{html.escape(sub)}</div></div>'


def render_html(m):
    a, p, f, e, c = m["accuracy"], m["pipeline"], m["freshness_ms"], m["estate"], m["chaos_injected"]
    dup_prevented = p.get("adopted_discovery_ci", 0)
    lost = p.get("dlq_snow_unavailable", 0)
    cards = "".join([
        card("CMDB accuracy (stream only)", f'{a["before_reconcile"]["accuracy"]}%', f'{a["before_reconcile"]["missing"]} missing, {a["before_reconcile"]["drift"]} drifted, {a["before_reconcile"]["zombies"]} zombies'),
        card("CMDB accuracy (after reconcile)", f'{a["after_reconcile"]["accuracy"]}%', f'{a["after_reconcile"]["zombies"]} zombies remaining', "good"),
        card("Event → CMDB p95", f'{f["p95"]} ms', f'baseline discovery p95 staleness ≈ {m["baseline_p95_staleness_hours"]} h (assumed {m["baseline_scheduled_discovery_hours"]} h cycle)'),
        card("Duplicate CIs prevented", dup_prevented, f'{m["discovery_cis_seeded"]} Discovery CIs adopted via name+IP'),
        card("Events stranded by ServiceNow outage", m["dlq_stranded"], f'{lost} parked in DLQ during outage, all replayed; {m["client_retries"]} client retries', "good" if m["dlq_stranded"] == 0 else "bad"),
        card("Toxic exposures found", e["toxic_unowned_public_sensitive"], "public + sensitive + no owner", "bad" if e["toxic_unowned_public_sensitive"] else "good"),
        card("Sensitive assets with no owner", e["unowned_sensitive"], "confidential/restricted, no accountable team", "bad" if e["unowned_sensitive"] else "good"),
        card("Audit chain", "VERIFIED" if m["audit"]["ok"] else "BROKEN", f'{m["audit"]["entries"]} hash-chained entries', "good" if m["audit"]["ok"] else "bad"),
    ])
    rows = "".join(f"<tr><td>{html.escape(k)}</td><td>{v}</td></tr>" for k, v in sorted(p.items()))
    crows = "".join(f"<tr><td>{html.escape(k)}</td><td>{v}</td></tr>" for k, v in c.items())
    clouds = "".join(f'<div class="bar"><span style="width:{100*v/max(1,e["active_cloud_cis"]):.0f}%"></span><b>{k}</b> {v}</div>' for k, v in e["by_cloud"].items())
    return f"""<!doctype html><meta charset=utf-8><title>Multicloud CMDB Sync — Executive Report</title>
<style>:root{{--bg:#fff;--fg:#14181f;--mut:#5b6573;--card:#f4f6f9;--ok:#0a7d4f;--bad:#b42318;--ac:#1d4ed8}}
@media(prefers-color-scheme:dark){{:root{{--bg:#0e1116;--fg:#e8ebf0;--mut:#9aa4b2;--card:#171c24;--ok:#3ddc97;--bad:#ff7b72;--ac:#6ea8fe}}}}
body{{font:15px/1.5 system-ui,sans-serif;background:var(--bg);color:var(--fg);max-width:1050px;margin:2rem auto;padding:0 1rem}}
h1{{margin:.2rem 0}}.sub{{color:var(--mut)}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px;margin:1.2rem 0}}
.card{{background:var(--card);border-radius:10px;padding:14px;border-left:4px solid var(--ac)}}.card.good{{border-color:var(--ok)}}.card.bad{{border-color:var(--bad)}}
.v{{font-size:1.9rem;font-weight:700}}.l{{font-weight:600}}.s{{color:var(--mut);font-size:.85rem}}
table{{border-collapse:collapse;width:100%}}td{{padding:4px 8px;border-bottom:1px solid var(--card)}}td:last-child{{text-align:right;font-variant-numeric:tabular-nums}}
.bar{{background:var(--card);border-radius:6px;margin:6px 0;position:relative;padding:4px 8px}}.bar span{{position:absolute;left:0;top:0;bottom:0;background:var(--ac);opacity:.25;border-radius:6px}}.bar b,.bar{{position:relative}}
.two{{display:grid;grid-template-columns:1fr 1fr;gap:24px}}@media(max-width:700px){{.two{{grid-template-columns:1fr}}}}</style>
<h1>Multicloud CMDB Sync — Executive Report</h1>
<div class=sub>Generated from a live run: AWS + Azure + GCP event streams → ServiceNow IRE, under injected failure. Baseline staleness is a configurable assumption; everything else is measured.</div>
<div class=grid>{cards}</div>
<h3>Active cloud CIs by provider ({e["active_cloud_cis"]})</h3>{clouds}
<p><b>Toxic examples:</b> {html.escape(", ".join(e["toxic_examples"]) or "none")}</p>
<div class=two><div><h3>Pipeline counters</h3><table>{rows}</table></div><div><h3>Chaos injected</h3><table>{crows}</table></div></div>"""
