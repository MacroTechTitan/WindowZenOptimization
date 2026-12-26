"""v1.7 #5b Wellness: no random or estimated input anywhere in the score."""
import ast
import random
import unittest
from unittest import mock

import app
from core.state import IS_WINDOWS, activity_data
from scanners import system

c = app.app.test_client()
KEYS = ("active_minutes", "idle_minutes", "wellness_score", "measured")


def run_session(idle_samples, step=30):
    """Feed a fixed idle-time sequence at fixed clock steps; return the result."""
    system._clock.update(last=None, active_s=0.0, idle_s=0.0)
    activity_data["break_count"] = 0
    t = [1000.0]
    for idle in idle_samples:
        system.update_wellness(idle_source=lambda i=idle: i, clock=lambda: t[0])
        t[0] += step
    return {k: activity_data[k] for k in KEYS}


class NoRandomInputs(unittest.TestCase):
    def test_system_module_does_not_use_random(self):
        with open(system.__file__, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imported |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertNotIn("random", imported)
        self.assertNotIn("secrets", imported)

    def test_rigging_random_changes_nothing(self):
        samples = [0, 5, 200, 400, 10, 0] * 20
        results = []
        for rigged in (0.0, 0.999999):
            with mock.patch.object(random, "random", return_value=rigged), \
                    mock.patch.object(random, "randint", return_value=7), \
                    mock.patch.object(random, "uniform", return_value=rigged):
                results.append(run_session(samples))
        self.assertEqual(results[0], results[1])
        with mock.patch.object(random, "random", side_effect=AssertionError("random used")):
            run_session(samples)

    def test_values_follow_the_measured_idle_clock(self):
        # 10 samples, 60 s apart, always active (input 1 s ago): 9 intervals of active time.
        r = run_session([1] * 10, step=60)
        self.assertEqual((r["active_minutes"], r["idle_minutes"]), (9, 0))
        # Idle the whole time (no input for 10+ minutes): all counted as idle.
        r = run_session([600 + i * 60 for i in range(11)], step=60)
        self.assertEqual((r["active_minutes"], r["idle_minutes"]), (0, 10))
        self.assertEqual(r["wellness_score"], 86)        # 85 - 0 + 0 + 10//10

    def test_gaps_are_not_counted(self):
        r = run_session([1, 1], step=3600)                # app not polled for an hour
        self.assertEqual(r["active_minutes"], system.MAX_GAP // 60)

    def test_unmeasurable_is_reported_not_guessed(self):
        r = run_session([None, None, None])
        self.assertEqual((r["active_minutes"], r["idle_minutes"], r["measured"]), (None, None, False))
        self.assertEqual(activity_data["idle_source"], "unavailable")
        self.assertEqual(r["wellness_score"], 85)

    @unittest.skipUnless(IS_WINDOWS, "Windows last-input clock")
    def test_real_source_reads(self):
        v = system.seconds_since_input()
        self.assertIsInstance(v, float)
        self.assertGreaterEqual(v, 0)

    def test_api(self):
        d = c.get("/api/activity").get_json()
        self.assertIn("idle_source", d)
        self.assertIn("measured", d)


if __name__ == "__main__":
    unittest.main()
