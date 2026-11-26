"""#18 Local-AI port map — read only. Listener rows are faked (same shape as
scanners.posture.collect_listeners); one live test opens a socket the test
itself owns on localhost to check the real path."""
import os
import socket
import unittest

from scanners.ai_ports import ai_ports


def L(port, process, pid=None, scope="local only", address="127.0.0.1", proto="TCP"):
    return {"proto": proto, "port": port, "process": process, "pid": pid,
            "scope": scope, "address": address}


class AiPortTests(unittest.TestCase):
    def test_labels_known_ports_and_flags_exposure(self):
        r = ai_ports([L(11434, "ollama.exe", scope="all/network", address="0.0.0.0"),
                      L(8188, "python.exe"), L(445, "System"), L(9999, "node.exe"),
                      L(7860, "python.exe", proto="UDP")])
        ports = [e["port"] for e in r["endpoints"]]
        self.assertEqual(ports, [11434, 8188, 9999], "exposed first; UDP and non-AI dropped")
        oll = r["endpoints"][0]
        self.assertTrue(oll["exposed"])
        self.assertEqual(oll["usual_service"], "Ollama API")
        self.assertEqual(r["exposed_count"], 1)
        self.assertIn("OLLAMA_HOST=127.0.0.1", r["message"])
        self.assertEqual(r["endpoints"][2]["ai_tool"], "Node.js", "AI tool on an unknown port")

    def test_this_app_is_labelled_not_flagged(self):
        r = ai_ports([L(5000, "python.exe", pid=os.getpid(), scope="all/network", address="0.0.0.0")])
        e = r["endpoints"][0]
        self.assertTrue(e["this_app"])
        self.assertFalse(e["exposed"])
        self.assertEqual(e["note"], "WindowZen itself")

    def test_nothing_listening(self):
        self.assertIn("No local AI endpoints", ai_ports([])["message"])

    def test_live_listener_owned_by_test(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        try:
            import app
            r = app.app.test_client().get("/api/ai-ports").get_json()
            port = s.getsockname()[1]
            mine = [e for e in r["endpoints"] if e["port"] == port]
            self.assertTrue(mine, "python-owned listener is an AI-tool endpoint")
            self.assertTrue(mine[0]["this_app"])
        finally:
            s.close()


if __name__ == "__main__":
    unittest.main()
