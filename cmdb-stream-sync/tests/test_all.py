import json, os, shutil, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from cmdbsync.audit import AuditLog, verify
from cmdbsync.demo import run_demo
from cmdbsync.mock_snow import MockServiceNow
from cmdbsync.normalizers import normalize, NormalizationError, UnsupportedEvent
from cmdbsync.servicenow import SnowClient, SnowError
from cmdbsync.simulator import CloudSim


class Normalizers(unittest.TestCase):
    def setUp(self):
        self.sim = CloudSim(1, 60)
        self.raws = self.sim.seed()

    def test_all_three_clouds_normalize_to_same_schema(self):
        evs = [normalize(r, self.sim.enrich_azure) for r in self.raws]
        self.assertEqual({e.cloud for e in evs}, {"aws", "azure", "gcp"})
        for e in evs:
            self.assertTrue(e.native_id and e.name and e.ci_class)

    def test_azure_ids_are_case_normalized(self):
        e = next(normalize(r, self.sim.enrich_azure) for r in self.raws if "subject" in r)
        self.assertEqual(e.native_id, e.native_id.lower())

    def test_garbage_and_noise(self):
        with self.assertRaises(NormalizationError): normalize({"garbage": True})
        noise = {"id": "x", "eventType": "Microsoft.Resources.ResourceWriteSuccess", "eventTime": "2026-01-01T00:00:00Z",
                 "subject": "/subscriptions/x/resourceGroups/r/providers/Microsoft.Compute/virtualMachines/v/extensions/e"}
        with self.assertRaises(UnsupportedEvent): normalize(noise)


class IRE(unittest.TestCase):
    def setUp(self):
        self.srv = MockServiceNow(flake=0.0); self.snow = SnowClient(self.srv.start(), "admin", "admin", backoff=0.01)
    def tearDown(self): self.srv.stop()

    def item(self, ts, state="running", corr="arn:x:1"):
        return {"className": "cmdb_ci_vm_instance", "values": {"name": "n1", "correlation_id": corr, "ip_address": "10.0.0.1",
                "u_cloud_state": state, "u_source_event_time": repr(ts)}}

    def test_stale_write_is_skipped(self):
        self.snow.ire_batch([self.item(200, "stopped")], "S")
        r = self.snow.ire_batch([self.item(100, "running")], "S")[0]
        self.assertEqual(r["operation"], "SKIPPED_STALE")
        self.assertEqual(self.snow.list_cis()[0]["u_cloud_state"], "stopped")

    def test_discovery_ci_is_adopted_not_duplicated(self):
        self.snow.ire_batch([{"className": "cmdb_ci_vm_instance", "values": {"name": "n1", "ip_address": "10.0.0.1", "u_source_event_time": "1"}}], "Disc")
        r = self.snow.ire_batch([self.item(time.time())], "CloudStream")[0]
        self.assertEqual((r["operation"], r["matchedBy"]), ("UPDATE", "name+ip"))
        self.assertEqual(len(self.snow.list_cis()), 1)

    def test_never_create_ci_just_to_retire_it(self):
        it = self.item(5); it["values"]["install_status"] = "7"
        self.assertEqual(self.snow.ire_batch([it], "S")[0]["operation"], "SKIPPED_DELETE_UNKNOWN")

    def test_retry_then_fail_on_outage(self):
        self.srv.outage = True
        with self.assertRaises(SnowError): self.snow.ire_batch([self.item(1)], "S")
        self.assertGreater(self.snow.retries, 0)

    def test_bad_credentials(self):
        bad = SnowClient(self.snow.base, "x", "y")
        with self.assertRaises(SnowError): bad.list_cis()


class Audit(unittest.TestCase):
    def test_tamper_detected(self):
        d = tempfile.mkdtemp(); p = f"{d}/a.jsonl"; a = AuditLog(p)
        for i in range(5): a.append("w", {"i": i})
        self.assertEqual(verify(p)[:2], (True, 5))
        lines = open(p).read().splitlines(); e = json.loads(lines[2]); e["detail"]["i"] = 999; lines[2] = json.dumps(e)
        open(p, "w").write("\n".join(lines) + "\n")
        ok, _, bad = verify(p); self.assertFalse(ok); self.assertEqual(bad, 3)
        shutil.rmtree(d)


class EndToEnd(unittest.TestCase):
    def test_hostile_run_converges_to_100pct_with_no_duplicates(self):
        d = tempfile.mkdtemp()
        m = run_demo(size=120, rounds=240, seed=11, out_dir=d, log=lambda *_: None)
        self.assertEqual(m["accuracy"]["after_reconcile"]["accuracy"], 100.0)
        self.assertEqual(m["_dup_check"], 0)
        self.assertEqual(m["dlq_stranded"], 0)
        self.assertTrue(m["audit"]["ok"])
        self.assertGreater(m["pipeline"].get("duplicates_dropped", 0), 0)
        self.assertGreater(m["pipeline"].get("adopted_discovery_ci", 0), 0)
        self.assertTrue(os.path.exists(f"{d}/report.html"))
        shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
