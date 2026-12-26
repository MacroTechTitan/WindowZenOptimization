"""v1.7 #1 PDF Viewer: Maximus PDF's viewer, embedded. Only .scratch files are opened."""
import os
import unittest
from unittest import mock

import app
from tests.aiw_support import scratch, write_file
from routes import pdfviewer

c = app.app.test_client()
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


class Viewer(unittest.TestCase):
    def test_vendored_viewer_is_served(self):
        self.assertTrue(pdfviewer.viewer_available())
        d = c.get("/api/pdf/status").get_json()
        self.assertTrue(d["available"])
        self.assertEqual(d["features"], ["View", "Search", "Zoom", "Print", "Save a copy"],
                         "only what Maximus PDF does; no editing claim")
        r = c.get(d["viewer_url"])
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Maximus", r.data)
        r.close()

    def test_worker_module_is_served_as_javascript(self):
        assets = os.path.join(pdfviewer.VIEWER_DIR, "assets")
        worker = next(n for n in os.listdir(assets) if n.endswith(".mjs"))
        r = c.get(f"/static/vendor/maximus-pdf/assets/{worker}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("javascript", r.mimetype)
        r.close()

    def test_no_extension_only_files_shipped(self):
        for name in ("manifest.json", "background.js", "sw.js"):
            self.assertFalse(os.path.exists(os.path.join(pdfviewer.VIEWER_DIR, name)), name)


class OpenFile(unittest.TestCase):
    def test_open_hands_the_file_over_by_token(self):
        path = write_file(os.path.join(scratch("pdf"), "My report.pdf"), content=PDF)
        d = c.post("/api/pdf/open", json={"path": path}).get_json()
        self.assertEqual(d["status"], "ok")
        self.assertTrue(d["url"].startswith(pdfviewer.VIEWER_URL + "?file=/api/pdf/file/"))
        self.assertTrue(d["url"].endswith("/My%20report.pdf"))
        self.assertNotIn("scratch", d["url"], "the path itself is never put in the URL")
        r = c.get(d["url"].split("?file=", 1)[1])
        self.assertEqual((r.status_code, r.mimetype, r.data), (200, "application/pdf", PDF))
        r.close()

    def test_refusals(self):
        folder = scratch("pdf-bad")
        txt = write_file(os.path.join(folder, "notes.pdf"), content=b"not a pdf at all")
        self.assertEqual(c.post("/api/pdf/open", json={"path": txt}).status_code, 400)
        self.assertEqual(c.post("/api/pdf/open", json={"path": "relative.pdf"}).status_code, 400)
        self.assertEqual(c.post("/api/pdf/open", json={}).status_code, 400)
        self.assertEqual(c.get("/api/pdf/file/not-a-token/x.pdf").status_code, 404)

    def test_tokens_are_bounded(self):
        path = write_file(os.path.join(scratch("pdf-many"), "a.pdf"), content=PDF)
        first = pdfviewer.register(path)
        for _ in range(pdfviewer.MAX_OPEN):
            pdfviewer.register(path)
        self.assertEqual(c.get(f"/api/pdf/file/{first}/a.pdf").status_code, 404)


class Missing(unittest.TestCase):
    def test_missing_viewer_is_an_install_state_not_a_fake(self):
        path = write_file(os.path.join(scratch("pdf-missing"), "a.pdf"), content=PDF)
        with mock.patch.object(pdfviewer, "viewer_available", return_value=False):
            self.assertFalse(c.get("/api/pdf/status").get_json()["available"])
            r = c.post("/api/pdf/open", json={"path": path})
            self.assertEqual(r.status_code, 409)
            self.assertIn("pdf.macrotechtitan.com", r.get_json()["message"])

    def test_visit_only_opens_maximus(self):
        with mock.patch("webbrowser.open", return_value=True) as wb:
            self.assertEqual(c.post("/api/pdf/visit", json={"url": "https://example.com"}).status_code, 400)
            wb.assert_not_called()
            self.assertEqual(c.post("/api/pdf/visit", json={"url": pdfviewer.MAXIMUS_URL}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
