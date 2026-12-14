"""#13 power, battery, thermal. powercfg /setactive never really runs."""
import os
import unittest
from unittest import mock

from tests.aiw_support import FakeRun, scratch
from cleaners import power
from core import session_state
from scanners import battery

BAL, HIGH = "381b4222-f694-41f0-9685-ff5bb260df2e", "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
LIST = f"Power Scheme GUID: {BAL}  (Balanced) *\nPower Scheme GUID: {HIGH}  (High performance)"
XML = b"""<?xml version="1.0"?><BatteryReport xmlns="http://schemas.microsoft.com/battery/2012"><Batteries><Battery>
<Id>DELL 1</Id><DesignCapacity>50000</DesignCapacity><FullChargeCapacity>40000</FullChargeCapacity>
<CycleCount>212</CycleCount></Battery><Battery><Id>B2</Id><DesignCapacity>0</DesignCapacity></Battery></Batteries>
<RecentUsage><UsageEntry LocalTimestamp="2026-12-06T21:29:00" Ac="0" EntryType="Active" ChargeCapacity="20000"
FullChargeCapacity="40000"/><UsageEntry EntryType="ReportGenerated" FullChargeCapacity="40000"/></RecentUsage></BatteryReport>"""


class Plans(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(session_state, "STATE_FILE", os.path.join(scratch("power15"), "state.json"))
        p.start()
        self.addCleanup(p.stop)
        self.run = FakeRun({("powercfg", "/list"): (0, LIST), ("powercfg", "/setactive"): (0, "")})

    def test_only_installed_plans_and_restore(self):
        self.assertEqual(power.set_plan(HIGH, False, self.run)[1], 400)
        self.assertEqual(power.set_plan("e9a42b02-d5df-448d-aa00-03f14749eb61", True, self.run)[1], 404)
        self.assertFalse(self.run.ran("powercfg", "/setactive"))
        self.assertEqual(power.set_plan(HIGH, True, self.run)[0]["status"], "ok")
        self.assertTrue(self.run.ran("powercfg", "/setactive", HIGH))
        self.assertEqual(power.restore_plan(True, self.run)[0]["restored"]["guid"], BAL)
        self.assertFalse(self.run.ran("powercfg", "/duplicatescheme"))


class Battery(unittest.TestCase):
    def test_key_numbers(self):
        d = battery.parse_report(XML)
        b, missing = d["batteries"]
        self.assertEqual((b["wear_percent"], b["cycles"], b["full_mwh"]), (20.0, 212, 40000))
        self.assertEqual((missing["wear_percent"], missing["cycles"]), (None, None))
        self.assertEqual([(u["charge_percent"], u["source"]) for u in d["usage"]], [(50, "Battery")])

    def test_no_battery_hides_the_panel(self):
        def none(path, xml):
            with open(path, "wb") as f:
                f.write(b"<BatteryReport><Batteries></Batteries></BatteryReport>")
            return True
        self.assertFalse(battery.report(none)["present"])
        self.assertTrue(battery.report(lambda p, x: False)["error"])


if __name__ == "__main__":
    unittest.main()
