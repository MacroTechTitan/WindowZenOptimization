"""#4 activity monitor. The only process ever ended is a dummy this test starts."""
import unittest
from collections import namedtuple

import psutil

from tests.aiw_support import reap, spawn_dummy
from scanners import activity

Addr = namedtuple("Addr", "ip port")
Conn = namedtuple("Conn", "laddr raddr type status pid")


class Activity(unittest.TestCase):
    def setUp(self):
        import app
        import routes.activity as ra
        self.ra = ra
        self.c = app.app.test_client()

    def test_processes(self):
        d = self.c.get("/api/usage/processes").get_json()
        rss = [p["rss"] for p in d["processes"]]
        self.assertEqual(rss, sorted(rss, reverse=True))
        for p in d["processes"]:
            self.assertTrue(0 <= p["cpu"] <= 100, p)
            self.assertNotEqual(p["pid"], 0)
        cpu = [p["cpu"] for p in activity.top_processes(sample=0.2, sort="cpu")["processes"]]
        self.assertEqual(cpu, sorted(cpu, reverse=True))

    def test_end_task_only_listed_and_confirmed(self):
        dummy = spawn_dummy()
        try:
            token = activity.token_for(psutil.Process(dummy.pid))
            self.ra._listed.clear()
            self.assertEqual(self.c.post("/api/usage/end-task", json={"token": token, "confirm": True})
                             .get_json()["terminated"], [])
            self.ra._listed.add(token)
            self.assertEqual(self.c.post("/api/usage/end-task", json={"token": token}).status_code, 400)
            self.assertTrue(psutil.pid_exists(dummy.pid))
            r = self.c.post("/api/usage/end-task", json={"token": token, "confirm": True}).get_json()
            self.assertEqual([t["pid"] for t in r["terminated"]], [dummy.pid])
        finally:
            reap(dummy)

    def test_network_groups_and_labels(self):
        me = psutil.Process().pid
        conns = [Conn(Addr("10.0.0.2", 5000), Addr("192.0.2.1", 443), 1, "ESTABLISHED", me),
                 Conn(Addr("10.0.0.2", 5001), Addr("192.0.2.1", 443), 1, "TIME_WAIT", None),
                 Conn(Addr("127.0.0.1", 5002), Addr("127.0.0.1", 80), 1, "ESTABLISHED", me),
                 Conn(Addr("0.0.0.0", 135), (), 1, "LISTEN", me)]
        d = activity.network_activity(conns)
        self.assertEqual([(p["pid"], p["total"]) for p in d["processes"]], [(me, 1), (None, 1)])
        self.assertTrue(d["limited"])
        self.assertIn("no exact per-app bandwidth figure", d["note"].replace("Windows has ", ""))


if __name__ == "__main__":
    unittest.main()
