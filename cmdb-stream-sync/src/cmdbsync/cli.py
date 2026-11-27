import argparse
import json
from .audit import verify
from .demo import run_demo
from .mock_snow import MockServiceNow
import threading


def main():
    ap = argparse.ArgumentParser(prog="cmdbsync", description="Multicloud CMDB sync via event streams -> ServiceNow IRE")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("demo", help="run the full live demo and write out/report.html")
    d.add_argument("--size", type=int, default=300); d.add_argument("--rounds", type=int, default=600)
    d.add_argument("--seed", type=int, default=7); d.add_argument("--out", default="out")
    d.add_argument("--baseline-hours", type=float, default=24.0); d.add_argument("--no-outage", action="store_true")
    sub.add_parser("mock-snow", help="run the ServiceNow-compatible mock until Ctrl-C")
    v = sub.add_parser("verify-audit", help="verify the hash chain"); v.add_argument("path", nargs="?", default="out/audit.jsonl")
    a = ap.parse_args()
    if a.cmd == "demo":
        m = run_demo(a.size, a.rounds, a.seed, a.out, a.baseline_hours, outage=not a.no_outage)
        print(json.dumps({k: m[k] for k in ("accuracy", "freshness_ms", "estate")}, indent=2))
    elif a.cmd == "mock-snow":
        s = MockServiceNow(); print("mock ServiceNow at", s.start(), "(admin/admin)"); threading.Event().wait()
    elif a.cmd == "verify-audit":
        ok, n, bad = verify(a.path); print(f"ok={ok} entries={n} first_bad_seq={bad}"); raise SystemExit(0 if ok else 2)


if __name__ == "__main__":
    main()
