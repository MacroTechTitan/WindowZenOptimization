"""The download is never behind an email: landing buttons and the download
page link to GitHub Releases, /download/<anything> renders, and an invalid
/verify-email link still shows the download. The email signup is optional.

analytics.json is snapshotted and restored because "/" counts a visit.
"""
import os
import re
import unittest
from unittest import mock

RELEASES = "https://github.com/MacroTechTitan/WindowZenOptimization/releases/latest"


class DownloadUngated(unittest.TestCase):
    def setUp(self):
        import app
        self.c = app.app.test_client()
        self._analytics = None
        if os.path.exists("analytics.json"):
            with open("analytics.json", "rb") as f:
                self._analytics = f.read()

    def tearDown(self):
        if self._analytics is not None:
            with open("analytics.json", "wb") as f:
                f.write(self._analytics)

    def test_landing_download_buttons_go_straight_to_releases(self):
        html = self.c.get("/").get_data(as_text=True)
        buttons = re.findall(r'<a [^>]*class="[^"]*(?:btn-hero-download|nav-btn-download)[^"]*"[^>]*>', html)
        self.assertGreaterEqual(len(buttons), 4)
        for b in buttons:
            self.assertIn(RELEASES, b)
            self.assertNotIn("openDownloadModal", b)
        self.assertNotIn("static/downloads/MTT_InfiniteOptimizer_Setup", html)

    def test_download_page_renders_for_any_token(self):
        for path in ("/download/not-a-real-token", "/download/x"):
            r = self.c.get(path)
            self.assertEqual(r.status_code, 200, path)
            body = r.get_data(as_text=True)
            self.assertIn(RELEASES, body)
            self.assertNotIn("static/downloads/", body)

    def test_invalid_verify_link_still_offers_download(self):
        r = self.c.get("/verify-email/not-a-real-token")
        self.assertEqual(r.status_code, 200)
        body = r.get_data(as_text=True)
        self.assertIn(RELEASES, body)
        self.assertIn("still download", body)

    def test_optional_signup_still_works_without_affecting_download(self):
        import routes.registration as reg
        store = {}
        with mock.patch.object(reg, "load_registrations", lambda: store), \
             mock.patch.object(reg, "save_registrations", lambda d: None), \
             mock.patch.object(reg, "send_verification_email", lambda e, t: True), \
             mock.patch.object(reg, "add_to_sendgrid_list", lambda e: None), \
             mock.patch.object(reg, "increment_analytics", lambda k: None):
            r = self.c.post("/api/register-download", json={"email": "someone@example.com"})
            self.assertEqual(r.status_code, 200)
            token = store["someone@example.com"]["token"]
            r = self.c.get(f"/verify-email/{token}")
            self.assertEqual(r.status_code, 302)
            body = self.c.get(f"/download/{token}").get_data(as_text=True)
            self.assertIn("someone@example.com", body)
            self.assertIn(RELEASES, body)


if __name__ == "__main__":
    unittest.main()
