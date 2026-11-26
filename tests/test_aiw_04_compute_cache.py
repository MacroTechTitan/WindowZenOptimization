"""#4 Stale compute-cache cleaner — ONLY against .scratch/ dummy caches.

APPDATA / LOCALAPPDATA / USERPROFILE are pointed at a scratch tree for the
duration of each test, so the real NVIDIA ComputeCache on this machine is
never touched.
"""
import os
import unittest

from tests.aiw_support import scratch, write_file
from scanners import compute_cache as sc
from cleaners import compute_cache as cc
from cleaners.deepclean import permanent_delete, PermanentDeleteRefused


class ComputeCacheTests(unittest.TestCase):
    def setUp(self):
        self.root = scratch("compute-cache")
        self.env = {k: os.environ.get(k) for k in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME")}
        os.environ["APPDATA"] = os.path.join(self.root, "Roaming")
        os.environ["LOCALAPPDATA"] = os.path.join(self.root, "Local")
        os.environ["USERPROFILE"] = os.path.join(self.root, "home")
        os.environ.pop("HOME", None)
        self.nv = os.path.join(self.root, "Roaming", "NVIDIA", "ComputeCache")
        self.tx = os.path.join(self.root, "home", ".cache", "torch_extensions")
        write_file(os.path.join(self.nv, "0", "a.bin"), 4096)
        write_file(os.path.join(self.nv, "index"), 100)
        write_file(os.path.join(self.tx, "py312_cu121", "ext", "ext.pyd"), 2048)
        self.bystander = write_file(os.path.join(self.root, "home", "model.safetensors"), 999)

    def tearDown(self):
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_scan_reports_sizes_and_reference_rows(self):
        r = sc.scan()
        by = {t["key"]: t for t in r["targets"]}
        self.assertEqual(by["cuda_compute_cache"]["bytes"], 4196)
        self.assertEqual(by["torch_extensions"]["bytes"], 2048)
        self.assertFalse(by["triton_cache"]["present"])
        self.assertTrue(any(x["key"] == "tensorrt" for x in r["reference"]))
        for root in sc.allowlist():
            self.assertTrue(root.startswith(os.path.normcase(self.root)), root)

    def test_requires_confirm(self):
        _, code = cc.clean(["cuda_compute_cache"], confirm=False)
        self.assertEqual(code, 400)
        self.assertTrue(os.path.exists(os.path.join(self.nv, "index")))

    def test_clean_selected_only_keeps_folder_and_bystanders(self):
        payload, code = cc.clean(["cuda_compute_cache"], confirm=True)
        self.assertEqual(code, 200)
        self.assertEqual(payload["bytes"], 4196)
        self.assertTrue(os.path.isdir(self.nv), "cache folder itself is kept")
        self.assertEqual(os.listdir(self.nv), [])
        self.assertTrue(os.path.exists(os.path.join(self.tx, "py312_cu121", "ext", "ext.pyd")),
                        "unselected cache untouched")
        self.assertTrue(os.path.exists(self.bystander), "model weights untouched")

    def test_unknown_key_refused(self):
        payload, code = cc.clean(["../../home", "hf_hub"], confirm=True)
        self.assertEqual(code, 400)

    def test_allowlist_refuses_paths_outside_it(self):
        with self.assertRaises(PermanentDeleteRefused):
            permanent_delete(self.bystander, sc.allowlist())
        self.assertTrue(os.path.exists(self.bystander))

    def test_undo_is_honest_about_permanent(self):
        import app
        cc.clean(["torch_extensions"], confirm=True)
        msg = app.app.test_client().post("/api/undo").get_json()["message"]
        self.assertIn("Cannot undo", msg)
        self.assertIn("regenerable", msg)


if __name__ == "__main__":
    unittest.main()
