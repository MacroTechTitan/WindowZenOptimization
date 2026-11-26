"""#12 Power-plan switch — powercfg is STUBBED; the real plan is never changed.

The stub keeps its own "active plan" so set/restore round-trips can be
checked; the state file is redirected into .scratch/.
"""
import os
import unittest

from tests.aiw_support import FakeRun, scratch
from core import session_state
from scanners import power as sp
from cleaners import power as cpow

CUSTOM = "12345678-abcd-abcd-abcd-123456789012"
ULT = "cbec5ff7-1b9b-498a-8778-497d549d4129"     # duplicated Ultimate: random GUID


class FakePowercfg(FakeRun):
    def __init__(self, plans, active):
        super().__init__()
        self.plans, self.active = plans, active
        self.responses[("powercfg", "/list")] = lambda a: (0, self.listing())
        self.responses[("powercfg", "/setactive")] = self.setactive

    def listing(self):
        lines = ["Existing Power Schemes (* Active)", "-----------------------------------"]
        for guid, name in self.plans:
            lines.append(f"Power Scheme GUID: {guid}  ({name}){' *' if guid == self.active else ''}")
        return "\n".join(lines)

    def setactive(self, args):
        if args[2] not in [g for g, _ in self.plans]:
            return 1, "Invalid Parameters"
        self.active = args[2]
        return 0, ""


DESKTOP = [(CUSTOM, "Customized Balanced"), (sp.BALANCED_GUID, "Balanced"),
           (sp.HIGH_GUID, "High performance"), (ULT, "Ultimate Performance")]
SERVER = [(sp.BALANCED_GUID, "Balanced")]


class PowerTests(unittest.TestCase):
    def setUp(self):
        self.root = scratch("power")
        self._file = session_state.STATE_FILE
        session_state.STATE_FILE = os.path.join(self.root, "workstation_state.json")

    def tearDown(self):
        session_state.STATE_FILE = self._file

    def test_lists_plans_and_finds_targets_by_guid_or_name(self):
        run = FakePowercfg(DESKTOP, CUSTOM)
        plans, err = sp.list_plans(run)
        self.assertEqual(err, "")
        self.assertEqual(len(plans), 4)
        self.assertEqual(sp.find_target(plans, "high")["guid"], sp.HIGH_GUID)
        self.assertEqual(sp.find_target(plans, "ultimate")["guid"], ULT)
        self.assertTrue(next(p for p in plans if p["guid"] == CUSTOM)["active"])

    def test_set_then_restore_is_exact(self):
        run = FakePowercfg(DESKTOP, CUSTOM)
        payload, code = cpow.set_compute_plan("ultimate", confirm=True, run=run)
        self.assertEqual(code, 200, payload)
        self.assertEqual(run.active, ULT)
        self.assertEqual(session_state.get("power_plan_prior")["guid"], CUSTOM)
        # A second switch must not overwrite the ORIGINAL saved plan.
        cpow.set_compute_plan("high", confirm=True, run=run)
        self.assertEqual(session_state.get("power_plan_prior")["guid"], CUSTOM)
        payload, code = cpow.restore_plan(confirm=True, run=run)
        self.assertEqual(code, 200)
        self.assertEqual(run.active, CUSTOM, "restored to the exact original plan")
        self.assertIsNone(session_state.get("power_plan_prior"))
        set_calls = [c[2] for c in run.calls if c[:2] == ["powercfg", "/setactive"]]
        self.assertEqual(set_calls, [ULT, sp.HIGH_GUID, CUSTOM])

    def test_server_without_high_perf_is_noop(self):
        run = FakePowercfg(SERVER, sp.BALANCED_GUID)
        payload, code = cpow.set_compute_plan("high", confirm=True, run=run)
        self.assertEqual(code, 200)
        self.assertEqual(payload["status"], "noop")
        self.assertIn("no High Performance plan", payload["message"])
        self.assertFalse(run.ran("powercfg", "/setactive"))
        self.assertIsNone(session_state.get("power_plan_prior"))

    def test_requires_confirm_and_valid_target(self):
        run = FakePowercfg(DESKTOP, CUSTOM)
        self.assertEqual(cpow.set_compute_plan("high", confirm=False, run=run)[1], 400)
        self.assertEqual(cpow.set_compute_plan("turbo", confirm=True, run=run)[1], 400)
        self.assertFalse(run.ran("powercfg", "/setactive"))

    def test_restore_with_nothing_saved_is_noop(self):
        payload, _ = cpow.restore_plan(confirm=True, run=FakePowercfg(DESKTOP, CUSTOM))
        self.assertEqual(payload["status"], "noop")

    def test_undo_restores_via_undo_log(self):
        import app
        import routes.clean as rc
        run = FakePowercfg(DESKTOP, CUSTOM)
        cpow.set_compute_plan("high", confirm=True, run=run)
        orig = cpow.restore_plan
        cpow.restore_plan = lambda confirm=False: orig(confirm=confirm, run=run)
        try:
            msg = app.app.test_client().post("/api/undo").get_json()["message"]
        finally:
            cpow.restore_plan = orig
        self.assertIn("Restored", msg)
        self.assertEqual(run.active, CUSTOM)

    def test_live_read_only_report(self):
        r = sp.power_report()          # real powercfg /list — read-only
        self.assertIn("plans", r)


if __name__ == "__main__":
    unittest.main()
