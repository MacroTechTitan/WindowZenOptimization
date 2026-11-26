"""#10 Checkpoint / run-output sweeper — ONLY against a .scratch/ project tree.

core.safety.create_restore_point is faked; recycling is real but only of the
scratch dummy folders.
"""
import os
import time
import unittest

from tests.aiw_support import scratch, write_file
from core import safety
from scanners.ai_storage import find_run_outputs


def build_project(root):
    proj = os.path.join(root, "proj")
    write_file(os.path.join(proj, "lightning_logs", "version_0", "checkpoints", "epoch=3.ckpt"), 4000)
    write_file(os.path.join(proj, "lightning_logs", "version_0", "hparams.yaml"), 50)
    write_file(os.path.join(proj, "wandb", "run-1", "files", "wandb-metadata.json"), 200)
    write_file(os.path.join(proj, "runs", "Nov01", "events.out.tfevents.123.host"), 900)
    write_file(os.path.join(proj, "outputs", "report.docx"), 300)          # generic, no ML files
    write_file(os.path.join(proj, "src", "train.py"), 100)
    write_file(os.path.join(proj, "node_modules", "checkpoints", "x.pt"), 999)  # skipped dir
    return proj


class RunsScanTests(unittest.TestCase):
    def setUp(self):
        self.root = scratch("runs-scan")
        self.proj = build_project(self.root)

    def test_finds_named_dirs_with_evidence_and_flags_generic(self):
        r = find_run_outputs([self.proj])
        by = {d["name"]: d for d in r["dirs"]}
        self.assertEqual(set(by), {"lightning_logs", "wandb", "runs", "outputs"})
        self.assertEqual(by["lightning_logs"]["bytes"], 4050)
        self.assertIn(".ckpt weights/checkpoints", by["lightning_logs"]["evidence"])
        self.assertIn("events", by["runs"]["evidence"])
        self.assertIn("check before removing", by["outputs"]["warning"])
        self.assertEqual(by["wandb"]["warning"], "")
        self.assertEqual(by["lightning_logs"]["age_days"], 0)

    def test_does_not_descend_into_matched_dir(self):
        r = find_run_outputs([self.proj])
        paths = [d["path"] for d in r["dirs"]]
        self.assertFalse(any(p.endswith(os.path.join("version_0", "checkpoints")) for p in paths))


class RunsRemoveRouteTests(unittest.TestCase):
    def setUp(self):
        self.root = scratch("runs-remove")
        self.proj = build_project(self.root)
        self._rp = safety.create_restore_point
        safety.create_restore_point = lambda description="": {"created": True, "message": "fake (test)"}
        import app
        self.c = app.app.test_client()

    def tearDown(self):
        safety.create_restore_point = self._rp

    def _scan(self):
        self.assertEqual(self.c.post("/api/runs/scan", json={"roots": [self.proj]}).status_code, 200)
        for _ in range(50):
            rep = self.c.get("/api/runs/report").get_json()
            if rep["status"] != "scanning":
                return rep
            time.sleep(0.1)
        self.fail("scan did not finish")

    def test_remove_selected_to_recycle_bin_only(self):
        rep = self._scan()
        target = next(d for d in rep["dirs"] if d["name"] == "lightning_logs")
        r = self.c.post("/api/runs/remove", json={"ids": [target["id"]], "confirm": True})
        d = r.get_json()
        self.assertEqual(r.status_code, 200, d)
        self.assertFalse(d["permanent"])
        self.assertFalse(os.path.exists(os.path.join(self.proj, "lightning_logs")))
        for keep in ("wandb", "runs", "outputs", "src"):
            self.assertTrue(os.path.exists(os.path.join(self.proj, keep)), keep)

    def test_unlisted_path_and_missing_confirm_refused(self):
        self._scan()
        src = os.path.join(self.proj, "src")
        r = self.c.post("/api/runs/remove", json={"ids": [src], "confirm": True})
        self.assertEqual(r.status_code, 400)
        rep = self._scan()
        r = self.c.post("/api/runs/remove", json={"ids": [rep["dirs"][0]["id"]]})
        self.assertEqual(r.status_code, 400)
        self.assertTrue(os.path.exists(src))
        self.assertTrue(os.path.exists(rep["dirs"][0]["path"]))

    def test_protected_root_refused_at_scan(self):
        r = self.c.post("/api/runs/scan", json={"roots": [os.environ.get("SystemRoot", r"C:\Windows")]})
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
