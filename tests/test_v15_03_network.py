"""#3 network toolkit. No outside host is contacted: the speed-test transport
is a stub and the only real ping goes to 127.0.0.1."""
import time
import unittest
from unittest import mock

from tests.aiw_support import FakePS
from scanners import nettools as n


class FakeConn:
    status_code = 200

    def request(self, method, path, body=None, headers=None):
        self.left = n.DOWN_CHUNK if "bytes=25" in path else 0

    def getresponse(self):
        outer = self

        class R:
            status = outer.status_code

            def read(self, size=None):
                take = min(outer.left, size or outer.left)
                outer.left -= take
                return bytes(take)
        return R()

    def putrequest(self, method, path):
        self.left = 0

    def putheader(self, *a):
        pass

    def endheaders(self):
        pass

    def send(self, data):
        time.sleep(0.001)

    def close(self):
        pass


class SpeedTest(unittest.TestCase):
    def run_with(self, conn):
        with mock.patch.object(n, "_connect", conn), mock.patch.object(n, "PHASE_MAX_BYTES", 30_000_000):
            n._speed.update(status="running", result=None)
            n._run_speed()
        return n.speed_status()

    def test_result(self):
        with mock.patch.object(n, "measure_latency", lambda: (12.0, 1.0)):
            d = self.run_with(FakeConn)
        self.assertEqual(d["status"], "done", d)
        self.assertGreater(d["result"]["down_mbps"], 0)
        self.assertGreater(d["result"]["up_mbps"], 0)
        self.assertIn("does not change", d["note"])

    def test_latency_is_a_median(self):
        times = iter([10.0, 11.0, 500.0, 10.0, 12.0])
        self.assertEqual(n.measure_latency(5, lambda: next(times))[0], 11.0)

    def test_stalled_server_is_flagged(self):
        sent = []

        def worker(phase):
            if not sent:
                sent.append(1)
                phase.add(1000)
            while not phase.done():
                time.sleep(0.01)
        p = n._Phase(worker, seconds=2, warmup=0.2)
        p.run(lambda f: None)
        self.assertTrue(p.unsteady)

    def test_failure_is_reported_not_invented(self):
        class Down(FakeConn):
            status_code = 503
        d = self.run_with(Down)
        self.assertEqual(d["status"], "failed")
        self.assertIsNone(d["result"])


class Probe(unittest.TestCase):
    def test_host_validation(self):
        for good in ("example.com", "1.1.1.1", "my-pc", "::1", "2606:4700::1111"):
            self.assertTrue(n.valid_host(good), good)
        for bad in ("", "-t", "/?", "a b", "x;y", "x&calc", "http://x", "-n 5 x", "a" * 300, "\n", "x\n"):
            self.assertFalse(n.valid_host(bad.strip(" ")), repr(bad))

    @unittest.skipUnless(n.IS_WINDOWS, "Windows only")
    def test_ping_localhost(self):
        import app
        c = app.app.test_client()
        self.assertEqual(c.post("/api/net/probe", json={"kind": "ping", "host": "-t"}).status_code, 400)
        self.assertEqual(c.post("/api/net/probe", json={"kind": "ping", "host": "127.0.0.1"}).status_code, 200)
        end = time.time() + 20
        while n.probe_status()["status"] == "running" and time.time() < end:
            time.sleep(0.1)
        self.assertIn("8 replies", n.probe_status()["summary"])

    def test_ping_summary(self):
        self.assertIn("No replies", n.summarize_ping("Request timed out."))
        self.assertIn("average 3 ms", n.summarize_ping(
            "Reply from 1.1.1.1: bytes=32 time=2ms TTL=57\nAntwort von 1.1.1.1: Bytes=32 Zeit=4ms TTL=57"))


class Connection(unittest.TestCase):
    def test_rows(self):
        ps = FakePS({"Get-NetIPConfiguration": {"adapters": [
            {"name": "Bluetooth", "status": "Disconnected", "ipv4": [], "gateway": [], "dns": []},
            {"name": "Ethernet", "status": "Up", "ipv4": "192.0.2.5", "gateway": ["192.0.2.1"],
             "dns": ["192.0.2.1", "192.0.2.1"]}]}})
        d = n.connection_info(ps)
        self.assertEqual([r["name"] for r in d["adapters"]], ["Ethernet", "Bluetooth"])
        self.assertEqual(d["adapters"][0]["ipv4"], ["192.0.2.5"])
        self.assertEqual(d["adapters"][0]["dns"], ["192.0.2.1"])

    def test_query_failure(self):
        self.assertFalse(n.connection_info(FakePS())["ok"])


class Page(unittest.TestCase):
    def test_one_network_page_with_the_existing_tools(self):
        import app
        html = app.app.test_client().get("/app/network").get_data(as_text=True)
        self.assertNotIn('id="page-internet"', html)
        page = html[html.index('id="page-network"'):html.index('id="page-system"')]
        for needle in ("App.tkSpeedTest()", "App.netDnsBenchmark()", "App.netMtuProbe()",
                       "App.netDeepReset()", "App.startNetworkFix()"):
            self.assertIn(needle, page)
        self.assertEqual(html.count("<div"), html.count("</div>"))


if __name__ == "__main__":
    unittest.main()
