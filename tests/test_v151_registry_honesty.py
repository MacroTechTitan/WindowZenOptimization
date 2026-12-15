"""v1.5.1: the registry scanner never returns fabricated findings.

Earlier builds generated registry "issues" with the random module and counted
them as real, and "fixed" them without touching anything. Registry scanning is
out of scope: every path must report an honest empty "not available" state.
"""
import ast
import os
import random
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _src(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


class RegistryScannerIsHonest(unittest.TestCase):
    def setUp(self):
        import app
        self.c = app.app.test_client()

    def _assert_empty(self, data):
        self.assertEqual(data["status"], "not_available")
        self.assertEqual(data["entries"], [])
        for k in ("orphaned_keys", "invalid_paths", "startup_items", "issues_found"):
            self.assertEqual(data[k], 0, k)
        self.assertIsNone(data["last_scan"])
        self.assertTrue(data["message"])

    def test_scanner_has_no_random_or_synthetic_code_path(self):
        tree = ast.parse(_src("scanners/registry.py"))
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        imported = {a.name.split(".")[0] for n in ast.walk(tree)
                    if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        imported |= {n.module.split(".")[0] for n in ast.walk(tree)
                     if isinstance(n, ast.ImportFrom) and n.module}
        for bad in ("random", "secrets", "uuid", "winreg"):
            self.assertNotIn(bad, imported | names, bad)
        for bad in ("randint", "choice", "sample", "shuffle", "SetValueEx", "DeleteKey", "DeleteValue"):
            self.assertNotIn(bad, attrs | names, bad)

    def test_scan_never_returns_findings_whatever_random_says(self):
        from scanners.registry import scan_registry
        from core.state import scan_results
        # If any random path survived, rigging random would surface entries.
        with mock.patch.object(random, "randint", return_value=99), \
             mock.patch.object(random, "choice", side_effect=lambda seq: seq[0]):
            for _ in range(25):
                self._assert_empty(scan_registry())
        self.assertEqual(scan_results["registry_issues"], 0)

    def test_fix_changes_nothing_and_claims_nothing(self):
        from scanners.registry import fix_registry
        with mock.patch("core.util.log_activity") as log:
            self.assertEqual(fix_registry(), 0)
        for call in log.call_args_list:
            self.assertNotIn("Fixed", str(call))

    def test_routes_report_not_available(self):
        self._assert_empty(self.c.get("/api/registry").get_json())
        self._assert_empty(self.c.post("/api/registry/scan").get_json())
        fixed = self.c.post("/api/registry/fix").get_json()
        self._assert_empty(fixed)
        self.assertEqual(fixed["fixed_count"], 0)
        self.assertEqual(self.c.get("/api/scan-results").get_json()["registry_issues"], 0)

    def test_no_weekly_registry_job_is_scheduled(self):
        from cleaners import runner
        added = []
        with mock.patch.object(runner.scheduler, "add_job",
                               side_effect=lambda *a, **k: added.append(k.get("id"))), \
             mock.patch.object(runner.scheduler, "remove_job"), \
             mock.patch("scanners.malware.apply_auto_update"):
            runner.setup_scheduler()
        self.assertNotIn("registry_scan", added)

    def test_registry_feature_is_not_offered_in_the_ui(self):
        dash = _src("templates/dashboard.html")
        for gone in ('data-page="registry"', 'id="page-registry"', "Registry Optimizer",
                     "App.scanRegistry", "App.fixRegistry", 'id="scan-registry"'):
            self.assertNotIn(gone, dash, gone)
        js = _src("static/js/app.js")
        for gone in ("/api/registry", "scanRegistry", "fixRegistry"):
            self.assertNotIn(gone, js, gone)
        landing = _src("templates/landing.html").lower()
        for gone in ("registry optimizer", "optimizes the registry", "weekly registry scan"):
            self.assertNotIn(gone, landing, gone)


if __name__ == "__main__":
    unittest.main()
