"""#5 HuggingFace cache manager — ONLY against a dummy hub in .scratch/.

HF_HUB_CACHE points at the scratch hub; core.safety.create_restore_point is
replaced by a fake so no real restore point is made. Recycling is real, but
only of the scratch dummy files.
"""
import os
import unittest

from tests.aiw_support import scratch, write_file
from core import safety
from scanners.ai_storage import scan_hf_repos
from cleaners.ai_storage import hf_catalog, collapse_hf_ids

OLD, NEW = "a" * 40, "b" * 40


def build_hub(root):
    hub = os.path.join(root, "hub")
    a = os.path.join(hub, "models--org--tiny-llm")
    write_file(os.path.join(a, "snapshots", OLD, "model.safetensors"), 3000)
    write_file(os.path.join(a, "snapshots", OLD, "config.json"), 100)
    write_file(os.path.join(a, "snapshots", NEW, "model.safetensors"), 5000)
    write_file(os.path.join(a, "snapshots", NEW, "config.json"), 100)
    write_file(os.path.join(a, "refs", "main"), content=NEW.encode())
    b = os.path.join(hub, "datasets--org--toy")
    write_file(os.path.join(b, "snapshots", OLD, "train.parquet"), 700)
    return hub, a, b


class HfScanTests(unittest.TestCase):
    def setUp(self):
        self.root = scratch("hf-cache")
        self.hub, self.a, self.b = build_hub(self.root)
        self._env = os.environ.get("HF_HUB_CACHE")
        os.environ["HF_HUB_CACHE"] = self.hub

    def tearDown(self):
        if self._env is None:
            os.environ.pop("HF_HUB_CACHE", None)
        else:
            os.environ["HF_HUB_CACHE"] = self._env

    def test_per_revision_sizes_refs_and_older_flag(self):
        r = scan_hf_repos()
        repo = next(x for x in r["repos"] if x["name"] == "org/tiny-llm")
        self.assertTrue(repo["duplicate_revisions"])
        revs = {x["revision"]: x for x in repo["revisions"]}
        self.assertEqual(revs[OLD]["bytes"], 3100)
        self.assertEqual(revs[NEW]["bytes"], 5100)
        self.assertEqual(revs[NEW]["refs"], ["main"])
        self.assertTrue(revs[OLD]["older_revision"])
        self.assertFalse(revs[NEW]["older_revision"])
        self.assertEqual(r["older_revision_bytes"], 3100)
        ds = next(x for x in r["repos"] if x["kind"] == "dataset")
        self.assertEqual(ds["name"], "org/toy")

    def test_symlinked_blobs_count_only_unique_bytes(self):
        hub = os.path.join(self.root, "hub2")
        repo = os.path.join(hub, "models--org--linked")
        shared = write_file(os.path.join(repo, "blobs", "sharedblob"), 4000)
        only_old = write_file(os.path.join(repo, "blobs", "oldblob"), 1000)
        for rev, files in ((OLD, {"w.bin": shared, "x.bin": only_old}), (NEW, {"w.bin": shared})):
            for name, target in files.items():
                link = os.path.join(repo, "snapshots", rev, name)
                os.makedirs(os.path.dirname(link), exist_ok=True)
                try:
                    os.symlink(target, link)
                except (OSError, NotImplementedError):
                    self.skipTest("this account cannot create symlinks (needs Developer Mode)")
        os.environ["HF_HUB_CACHE"] = hub
        r = scan_hf_repos()
        revs = {x["revision"]: x for x in r["repos"][0]["revisions"]}
        self.assertEqual(revs[OLD]["bytes"], 1000, "shared blob is not freed by removing OLD")
        self.assertEqual(revs[NEW]["bytes"], 0)
        self.assertEqual(revs[OLD]["shared_bytes"], 4000)

    def test_catalog_and_collapse(self):
        cat = hf_catalog(scan_hf_repos())
        rid = f"{self.a}|*"
        self.assertIn(rid, cat)
        self.assertIn(f"{self.a}|{OLD}", cat)
        self.assertEqual(collapse_hf_ids([rid, f"{self.a}|{OLD}"]), [rid])


class HfRemoveRouteTests(unittest.TestCase):
    def setUp(self):
        self.root = scratch("hf-remove")
        self.hub, self.a, self.b = build_hub(self.root)
        self._env = os.environ.get("HF_HUB_CACHE")
        os.environ["HF_HUB_CACHE"] = self.hub
        self._rp = safety.create_restore_point
        safety.create_restore_point = lambda description="": {"created": True, "message": "fake (test)"}
        import app
        self.c = app.app.test_client()

    def tearDown(self):
        safety.create_restore_point = self._rp
        if self._env is None:
            os.environ.pop("HF_HUB_CACHE", None)
        else:
            os.environ["HF_HUB_CACHE"] = self._env

    def test_requires_scan_and_confirm(self):
        self.c.get("/api/hf-cache/scan")
        r = self.c.post("/api/hf-cache/remove", json={"ids": [f"{self.a}|{OLD}"]})
        self.assertEqual(r.status_code, 400)
        self.assertTrue(os.path.isdir(os.path.join(self.a, "snapshots", OLD)))

    def test_unlisted_path_refused(self):
        self.c.get("/api/hf-cache/scan")
        outside = write_file(os.path.join(self.root, "not-in-report.bin"), 10)
        r = self.c.post("/api/hf-cache/remove", json={"ids": [f"{outside}|*"], "confirm": True})
        self.assertEqual(r.status_code, 400)
        self.assertTrue(os.path.exists(outside))

    def test_remove_older_revision_to_recycle_bin(self):
        self.c.get("/api/hf-cache/scan")
        r = self.c.post("/api/hf-cache/remove", json={"ids": [f"{self.a}|{OLD}"], "confirm": True})
        d = r.get_json()
        self.assertEqual(r.status_code, 200, d)
        self.assertFalse(d["permanent"])
        self.assertTrue(d["restore_point"]["created"])
        self.assertFalse(os.path.exists(os.path.join(self.a, "snapshots", OLD)))
        self.assertTrue(os.path.exists(os.path.join(self.a, "snapshots", NEW, "model.safetensors")))
        self.assertTrue(os.path.isdir(self.b), "other repo untouched")

    def test_restore_point_failure_blocks_until_confirmed(self):
        safety.create_restore_point = lambda description="": {"created": False, "message": "not admin (test)"}
        self.c.get("/api/hf-cache/scan")
        r = self.c.post("/api/hf-cache/remove", json={"ids": [f"{self.b}|*"], "confirm": True})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["status"], "restore_point_failed")
        self.assertTrue(os.path.isdir(self.b), "nothing removed without a restore point")
        r = self.c.post("/api/hf-cache/remove", json={"ids": [f"{self.b}|*"], "confirm": True,
                                                      "proceed_without_restore_point": True})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(os.path.exists(self.b))


if __name__ == "__main__":
    unittest.main()
