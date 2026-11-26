"""#9 Dataset-sprawl finder — report only, against a .scratch/ tree."""
import os
import time
import unittest

from tests.aiw_support import scratch, write_file
from scanners.ai_storage import find_datasets

MB = 1024 * 1024


def sparse(path, size):
    """A file of ``size`` bytes without writing them (sparse/extended)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.truncate(size)
    return path


class DatasetTests(unittest.TestCase):
    def setUp(self):
        self.root = scratch("datasets")
        self.dl = os.path.join(self.root, "Downloads")
        self.hub = os.path.join(self.root, "hfhome", "hub")
        self._env = os.environ.get("HF_HUB_CACHE")
        os.environ["HF_HUB_CACHE"] = self.hub
        sparse(os.path.join(self.dl, "imagenet", "train-00001.parquet"), 300 * MB)
        sparse(os.path.join(self.dl, "imagenet", "train-00002.parquet"), 200 * MB)
        sparse(os.path.join(self.dl, "llama-3-8b.Q4.gguf"), 150 * MB)
        sparse(os.path.join(self.dl, "small.csv"), 2 * MB)                       # under threshold
        sparse(os.path.join(self.dl, "movie.mkv"), 900 * MB)                     # not dataset-shaped
        sparse(os.path.join(self.dl, "node_modules", "x", "big.bin"), 500 * MB)  # skipped dir
        sparse(os.path.join(self.hub, "models--a--b", "snapshots", "r", "w.safetensors"), 400 * MB)

    def tearDown(self):
        if self._env is None:
            os.environ.pop("HF_HUB_CACHE", None)
        else:
            os.environ["HF_HUB_CACHE"] = self._env

    def test_groups_by_folder_and_excludes_known_model_dirs(self):
        r = find_datasets([self.dl, os.path.join(self.root, "hfhome")], min_mb=100)
        folders = [g["folder"] for g in r["groups"]]
        self.assertEqual(folders, [os.path.join(self.dl, "imagenet"), self.dl])
        self.assertEqual(r["groups"][0]["count"], 2)
        self.assertEqual(r["groups"][0]["bytes"], 500 * MB)
        self.assertEqual(r["total_bytes"], 650 * MB)
        self.assertTrue(r["report_only"])
        self.assertIn("datasets/weights in Downloads", r["headline"])
        names = {f["name"] for g in r["groups"] for f in g["files"]}
        self.assertNotIn("w.safetensors", names, "HF hub is a known model dir")
        self.assertNotIn("big.bin", names, "node_modules skipped")
        self.assertNotIn("movie.mkv", names)

    def test_threshold(self):
        r = find_datasets([self.dl], min_mb=250)
        self.assertEqual(r["total_bytes"], 300 * MB)

    def test_route_validates_roots_and_reports(self):
        import app
        c = app.app.test_client()
        bad = c.post("/api/datasets/scan", json={"roots": [r"C:\Windows"]})
        self.assertEqual(bad.status_code, 400)
        ok = c.post("/api/datasets/scan", json={"roots": [self.dl], "min_mb": 100})
        self.assertEqual(ok.status_code, 200)
        for _ in range(50):
            rep = c.get("/api/datasets/report").get_json()
            if rep["status"] != "scanning":
                break
            time.sleep(0.1)
        self.assertEqual(rep["status"], "complete")
        self.assertEqual(rep["total_bytes"], 650 * MB)
        self.assertIn("suggested_roots", rep)
        self.assertTrue(all(os.path.exists(os.path.join(self.dl, "imagenet", f))
                            for f in ("train-00001.parquet", "train-00002.parquet")), "nothing deleted")


if __name__ == "__main__":
    unittest.main()
