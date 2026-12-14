"""#12 privacy cleaner. Runs only on databases and folders made in .scratch
and on a registry key this test creates. No real browser data is touched."""
import os
import sqlite3
import unittest
import uuid
import winreg
from unittest import mock

from tests.aiw_support import scratch, write_file
from cleaners import privacy


def make_db(path, script):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript(script)
    db.commit()
    db.close()
    return path


def rows(path, sql):
    db = sqlite3.connect(path)
    try:
        return db.execute(sql).fetchall()
    finally:
        db.close()


CHROMIUM = """CREATE TABLE meta(key, value); INSERT INTO meta VALUES('version','70');
CREATE TABLE urls(id INTEGER PRIMARY KEY AUTOINCREMENT, url); INSERT INTO urls(url) VALUES('https://a'),('https://b');
CREATE TABLE visits(id, url); INSERT INTO visits VALUES(1,1);
CREATE TABLE downloads(id, target_path); INSERT INTO downloads VALUES(1,'x.zip');
CREATE TABLE downloads_url_chains(id, url); INSERT INTO downloads_url_chains VALUES(1,'https://a/x.zip');"""

FIREFOX = """CREATE TABLE moz_origins(id INTEGER PRIMARY KEY, host); INSERT INTO moz_origins VALUES(1,'kept'),(2,'gone');
CREATE TABLE moz_places(id INTEGER PRIMARY KEY, url, visit_count, last_visit_date, origin_id);
INSERT INTO moz_places VALUES(1,'https://kept',4,99,1),(2,'https://gone',2,98,2);
CREATE TABLE moz_bookmarks(id, fk, title); INSERT INTO moz_bookmarks VALUES(1,1,'Kept'),(2,NULL,'Folder');
CREATE TABLE moz_historyvisits(id, place_id); INSERT INTO moz_historyvisits VALUES(1,1),(2,2);
CREATE TABLE moz_anno_attributes(id, name); INSERT INTO moz_anno_attributes VALUES(1,'downloads/metaData'),(2,'other');
CREATE TABLE moz_annos(id, place_id, anno_attribute_id); INSERT INTO moz_annos VALUES(1,1,1),(2,1,2);"""


class Browsers(unittest.TestCase):
    def setUp(self):
        root = scratch("privacy")
        self.local, self.roaming = os.path.join(root, "Local"), os.path.join(root, "Roaming")
        self.chrome = os.path.join(self.local, r"Google\Chrome\User Data\Default")
        self.history = make_db(os.path.join(self.chrome, "History"), CHROMIUM)
        self.cookies = write_file(os.path.join(self.chrome, r"Network\Cookies"), 4096)
        self.bookmarks = write_file(os.path.join(self.chrome, "Bookmarks"), 10)
        self.logins = write_file(os.path.join(self.chrome, "Login Data"), 10)
        self.cached = write_file(os.path.join(self.chrome, r"Cache\Cache_Data\f_000001"), 5000)
        self.places = make_db(os.path.join(self.roaming, r"Mozilla\Firefox\Profiles\x.default\places.sqlite"), FIREFOX)
        p = mock.patch.dict(os.environ, {"LOCALAPPDATA": self.local, "APPDATA": self.roaming})
        p.start()
        self.addCleanup(p.stop)

    def clear(self, *ids, running=()):
        return privacy.clear(ids, running=set(running))["rows"]

    def test_detects_only_present_browsers(self):
        groups = {i["group"] for i in privacy.catalog()}
        self.assertEqual(groups, {"Chrome", "Firefox", "Windows"})

    def test_each_category_touches_only_its_own_data(self):
        self.clear("chrome:history")
        self.assertEqual(rows(self.history, "SELECT count(*) FROM urls"), [(0,)])
        self.assertEqual(rows(self.history, "SELECT count(*) FROM downloads"), [(1,)])
        self.assertEqual(rows(self.history, "SELECT value FROM meta"), [("70",)])
        self.assertTrue(os.path.exists(self.cookies) and os.path.exists(self.cached))
        self.clear("chrome:downloads")
        self.assertEqual(rows(self.history, "SELECT count(*) FROM downloads_url_chains"), [(0,)])
        r = self.clear("chrome:cookies", "chrome:cache")
        self.assertEqual([x["bytes"] for x in r], [4096, 5000])
        self.assertFalse(os.path.exists(self.cookies) or os.path.exists(self.cached))
        self.assertTrue(os.path.exists(self.bookmarks) and os.path.exists(self.logins))

    def test_running_browser_is_left_alone_not_closed(self):
        with mock.patch("psutil.Process.terminate") as t, mock.patch("psutil.Process.kill") as k:
            r = self.clear("chrome:cookies", "chrome:history", running=["chrome.exe"])
        self.assertTrue(all("is running" in x["error"] for x in r))
        self.assertTrue(os.path.exists(self.cookies))
        self.assertEqual(rows(self.history, "SELECT count(*) FROM urls"), [(2,)])
        self.assertFalse(t.called or k.called)

    def test_locked_database_is_reported(self):
        db = sqlite3.connect(self.history, isolation_level=None)
        db.execute("BEGIN EXCLUSIVE")
        real = sqlite3.connect
        try:
            with mock.patch.object(privacy.sqlite3, "connect", lambda p, **k: real(p, **{**k, "timeout": 0})):
                r = self.clear("chrome:history")[0]
        finally:
            db.execute("ROLLBACK")
            db.close()
        self.assertTrue(r["error"])
        self.assertEqual(rows(self.history, "SELECT count(*) FROM urls"), [(2,)])

    def test_firefox_keeps_bookmarks(self):
        self.clear("firefox:downloads")
        self.assertEqual(rows(self.places, "SELECT id FROM moz_annos"), [(2,)])
        self.clear("firefox:history")
        self.assertEqual(rows(self.places, "SELECT url, visit_count FROM moz_places"), [("https://kept", 0)])
        self.assertEqual(rows(self.places, "SELECT host FROM moz_origins"), [("kept",)])
        self.assertEqual(rows(self.places, "SELECT count(*) FROM moz_bookmarks"), [(2,)])

    def test_unknown_ids_do_nothing(self):
        self.assertEqual(self.clear(r"C:\Users", "chrome:passwords"), [])


class Guards(unittest.TestCase):
    def test_never_leaves_the_category_folder(self):
        root = scratch("privacy-guard")
        outside = write_file(os.path.join(root, "outside.txt"))
        self.assertTrue(privacy._remove(outside, os.path.join(root, "cache")))
        self.assertTrue(os.path.exists(outside))

    def test_registry_key_is_emptied_but_kept(self):
        path = rf"Software\WZTest-{uuid.uuid4().hex[:8]}"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as k:
            winreg.SetValueEx(k, "a", 0, winreg.REG_SZ, "cmd")
            winreg.CreateKey(k, ".txt").Close()
        self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, path)
        self.assertEqual(privacy._count_key(path), 1)
        self.assertEqual(privacy._clear_key(path), 1)
        self.assertEqual(privacy._count_key(path), 0)

    def test_route_needs_selection_and_confirm(self):
        import app
        c = app.app.test_client()
        with mock.patch("routes.privacy.clear") as cleared:
            for body in ({}, {"confirm": True}, {"confirm": True, "ids": []}, {"ids": ["windows:run"]}):
                self.assertEqual(c.post("/api/privacy/clear", json=body).status_code, 400)
            with mock.patch("core.safety.create_restore_point", lambda *a: {"created": False, "message": "no"}):
                r = c.post("/api/privacy/clear", json={"confirm": True, "ids": ["windows:run"]})
            self.assertEqual(r.status_code, 409)
        cleared.assert_not_called()

    def test_scope_label(self):
        self.assertIn("does not make you anonymous online", privacy.SCOPE)


if __name__ == "__main__":
    unittest.main()
