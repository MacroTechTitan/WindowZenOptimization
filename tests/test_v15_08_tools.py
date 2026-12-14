"""#8 useful tools list: valid data, and only listed links can be opened."""
import unittest
from unittest import mock

import app


class Tools(unittest.TestCase):
    def setUp(self):
        self.c = app.app.test_client()
        self.tools = self.c.get("/api/useful-tools").get_json()["tools"]

    def test_every_entry_is_complete(self):
        self.assertGreater(len(self.tools), 10)
        for t in self.tools:
            self.assertTrue(all(t[k] for k in ("category", "name", "what")), t)
            self.assertTrue(t["url"].startswith("https://"))
            self.assertNotRegex(t["url"], r"[?&](ref|aff|utm_|tag)")

    def test_opens_in_system_browser_only_if_listed(self):
        with mock.patch("webbrowser.open", return_value=True) as opened:
            self.assertEqual(self.c.post("/api/promos/open", json={"url": self.tools[0]["url"]}).status_code, 200)
            self.assertEqual(self.c.post("/api/promos/open", json={"url": "https://example.com"}).status_code, 400)
        opened.assert_called_once_with(self.tools[0]["url"], new=2)


if __name__ == "__main__":
    unittest.main()
