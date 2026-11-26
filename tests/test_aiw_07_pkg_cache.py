"""#7 Package wheel-cache cleaner.

Purge commands are STUBBED (FakeRun + fake `which`): no real pip/npm cache is
ever purged — the tests assert on the command that WOULD run. The raw-delete
fallback runs only against default folders redirected into .scratch/.
"""
import os
import unittest

from tests.aiw_support import FakeRun, scratch, write_file
from scanners.ai_storage import package_caches, package_cache_allowlist
from cleaners.ai_storage import clean_package_caches


class PkgCacheTests(unittest.TestCase):
    def setUp(self):
        self.root = scratch("pkg-cache")
        self.env = {k: os.environ.get(k) for k in ("LOCALAPPDATA", "USERPROFILE", "HOME")}
        os.environ["LOCALAPPDATA"] = os.path.join(self.root, "Local")
        os.environ["USERPROFILE"] = os.path.join(self.root, "home")
        os.environ.pop("HOME", None)
        self.pip_dir = os.path.join(self.root, "Local", "pip", "Cache")
        self.npm_dir = os.path.join(self.root, "Local", "npm-cache")
        self.uv_dir = os.path.join(self.root, "Local", "uv", "cache")
        write_file(os.path.join(self.pip_dir, "wheels", "a.whl"), 5000)
        write_file(os.path.join(self.npm_dir, "_cacache", "x"), 3000)
        write_file(os.path.join(self.uv_dir, "wheels-v1", "b.whl"), 2000)
        self.which = {"pip": r"C:\fake\pip.exe", "npm": r"C:\fake\npm.cmd"}.get

    def tearDown(self):
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def run_fake(self):
        return FakeRun({
            (r"C:\fake\pip.exe", "cache", "dir"): (0, self.pip_dir),
            (r"C:\fake\npm.cmd", "config", "get", "cache"): (0, self.npm_dir),
            (r"C:\fake\pip.exe", "cache", "purge"): (0, "Files removed: 1"),
            (r"C:\fake\npm.cmd", "cache", "clean", "--force"): (0, ""),
        })

    def test_scan_reports_tool_method_and_fallback(self):
        r = package_caches(self.run_fake(), self.which)
        by = {c["key"]: c for c in r["caches"]}
        self.assertEqual(by["pip"]["bytes"], 5000)
        self.assertEqual(by["pip"]["method"], "pip cache purge")
        self.assertEqual(by["npm"]["method"], "npm cache clean --force")
        self.assertIn("tool not on PATH", by["uv"]["method"])
        self.assertTrue(by["uv"]["cleanable"])
        self.assertFalse(by["conda"]["cleanable"])
        self.assertEqual(package_cache_allowlist("conda"), [], "conda never raw-deleted")

    def test_tool_present_uses_its_own_purge_only(self):
        run = self.run_fake()
        report = package_caches(run, self.which)
        payload, code = clean_package_caches(["pip", "npm"], report, confirm=True, run=run)
        self.assertEqual(code, 200)
        self.assertTrue(run.ran(r"C:\fake\pip.exe", "cache", "purge"))
        self.assertTrue(run.ran(r"C:\fake\npm.cmd", "cache", "clean", "--force"))
        self.assertTrue(os.path.exists(os.path.join(self.pip_dir, "wheels", "a.whl")),
                        "stubbed purge: the app itself deleted nothing")

    def test_fallback_deletes_default_folder_contents_only(self):
        run = self.run_fake()
        report = package_caches(run, self.which)
        bystander = write_file(os.path.join(self.root, "Local", "uv", "keep.txt"), 10)
        payload, code = clean_package_caches(["uv"], report, confirm=True, run=run)
        self.assertEqual(code, 200)
        self.assertEqual(payload["bytes"], 2000)
        self.assertTrue(os.path.isdir(self.uv_dir))
        self.assertEqual(os.listdir(self.uv_dir), [])
        self.assertTrue(os.path.exists(bystander))

    def test_tool_reported_odd_dir_is_never_raw_deleted(self):
        weird = os.path.join(self.root, "projects")
        write_file(os.path.join(weird, "important.txt"), 10)
        run = FakeRun({(r"C:\fake\npm.cmd", "config", "get", "cache"): (0, weird)})
        report = package_caches(run, {"npm": r"C:\fake\npm.cmd"}.get)
        npm = next(c for c in report["caches"] if c["key"] == "npm")
        self.assertEqual(npm["dirs"], [weird], "it may be sized")
        self.assertIn(os.path.normcase(os.path.abspath(self.npm_dir)), package_cache_allowlist("npm"))
        self.assertNotIn(os.path.normcase(os.path.abspath(weird)), package_cache_allowlist("npm"))

    def test_requires_confirm_and_scan(self):
        _, code = clean_package_caches(["pip"], {}, confirm=False)
        self.assertEqual(code, 400)
        payload, code = clean_package_caches(["pip"], {}, confirm=True)
        self.assertEqual(payload["results"][0]["status"], "refused")


if __name__ == "__main__":
    unittest.main()
