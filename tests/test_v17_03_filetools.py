"""v1.7 #3 File Tools. Everything acts on .scratch dummies this test created.
The restore point is faked; Recycle Bin calls are recorded, not made."""
import os
import unittest
from unittest import mock

import app
from tests.aiw_support import scratch, write_file
from core import filetools as ft
from core import safety

c = app.app.test_client()


def names(folder):
    return sorted(os.listdir(folder))


class FakeRP:
    def __enter__(self):
        self._p = mock.patch.object(safety, "create_restore_point",
                                    lambda description="": {"created": True, "message": "fake (test)"})
        self._p.start()

    def __exit__(self, *a):
        self._p.stop()


# ═══ (a) Renamer ═══════════════════════════════════════════════
class Renamer(unittest.TestCase):
    def setUp(self):
        self.d = scratch("ft-rename")
        for n in ("Holiday 1.JPG", "holiday 2.jpg", "notes.txt"):
            write_file(os.path.join(self.d, n), content=n.encode())

    def preview(self, rules, **kw):
        r = c.post("/api/ftools/rename/preview", json={"folder": self.d, "rules": rules, **kw})
        self.assertEqual(r.status_code, 200, r.get_json())
        return r.get_json()

    def test_preview_changes_nothing_then_apply_and_undo(self):
        before = names(self.d)
        p = self.preview({"find": "holiday", "replace": "Trip", "case": "lower",
                          "number": {"start": 1, "pad": 2, "position": "prefix", "sep": "_"}})
        self.assertEqual(names(self.d), before, "preview renames nothing")
        self.assertEqual([r["new"] for r in p["rows"]], ["01_trip 1.JPG", "02_trip 2.jpg", "03_notes.txt"])
        self.assertEqual(c.post("/api/ftools/rename/apply", json={"plan_id": p["plan_id"]}).status_code, 400,
                         "needs confirm")
        r = c.post("/api/ftools/rename/apply", json={"plan_id": p["plan_id"], "confirm": True}).get_json()
        self.assertEqual(len(r["renamed"]), 3)
        self.assertEqual(names(self.d), ["01_trip 1.JPG", "02_trip 2.jpg", "03_notes.txt"])
        with open(os.path.join(self.d, "03_notes.txt"), "rb") as f:
            self.assertEqual(f.read(), b"notes.txt", "content untouched")
        self.assertEqual(c.post("/api/ftools/rename/apply", json={"plan_id": p["plan_id"], "confirm": True}).status_code,
                         400, "a plan is used once")
        undo = c.get("/api/ftools/rename/undo").get_json()["undo"]
        self.assertEqual(undo["count"], 3)
        r = c.post("/api/ftools/rename/undo", json={"id": undo["id"], "confirm": True}).get_json()
        self.assertEqual(r["restored"], 3)
        self.assertEqual(names(self.d), before)

    def test_never_overwrites(self):
        write_file(os.path.join(self.d, "taken.txt"), content=b"keep")
        p = self.preview({"find": "notes", "replace": "taken"})
        row = next(r for r in p["rows"] if r["old"] == "notes.txt")
        self.assertEqual(row["status"], "skip")
        p2 = self.preview({"find": "notes", "replace": "taken"}, collisions="number")
        self.assertEqual(next(r for r in p2["rows"] if r["old"] == "notes.txt")["new"], "taken (2).txt")
        # A file appears at the target between preview and apply: not overwritten.
        p3 = self.preview({"suffix": "-x"})
        write_file(os.path.join(self.d, "notes-x.txt"), content=b"arrived later")
        r = c.post("/api/ftools/rename/apply", json={"plan_id": p3["plan_id"], "confirm": True}).get_json()
        self.assertTrue(any("not overwritten" in e["error"] for e in r["errors"]))
        with open(os.path.join(self.d, "notes-x.txt"), "rb") as f:
            self.assertEqual(f.read(), b"arrived later")
        self.assertIn("notes.txt", names(self.d))

    def test_invalid_names_and_duplicates_in_plan(self):
        p = self.preview({"case": "lower"})
        self.assertEqual(sum(r["status"] == "skip" for r in p["rows"]), 0)
        p = self.preview({"find": "holiday ", "replace": ""})        # "1.JPG", "2.jpg": fine
        self.assertEqual(p["counts"]["rename"], 2)
        p = self.preview({"strip": "0123456789", "find": "holiday", "replace": "x"})  # both become "x .jpg"
        statuses = sorted(r["status"] for r in p["rows"] if r["old"] != "notes.txt")
        self.assertEqual(statuses, ["rename", "skip"], "two files never get the same new name")
        r = c.post("/api/ftools/rename/preview", json={"folder": self.d, "rules": {"suffix": "a:b"}})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(ft.name_problem("CON.txt"), "a name Windows reserves")

    def test_system_folders_refused(self):
        r = c.post("/api/ftools/rename/preview",
                   json={"folder": os.environ.get("SystemRoot", r"C:\Windows"), "rules": {"suffix": "x"}})
        self.assertEqual(r.status_code, 400)


# ═══ (b) Usage report ══════════════════════════════════════════
class Usage(unittest.TestCase):
    def test_sizes_and_drill_down_delete_nothing(self):
        d = scratch("ft-usage")
        write_file(os.path.join(d, "big", "a.bin"), size=5000)
        write_file(os.path.join(d, "big", "inner", "b.bin"), size=3000)
        write_file(os.path.join(d, "small", "c.bin"), size=100)
        write_file(os.path.join(d, "top.bin"), size=10)
        before = sorted(os.walk(d))
        self.assertEqual(ft.start_usage(d, background=False)["status"], "ok")
        n = ft.usage_node()
        self.assertEqual((n["bytes"], n["files"], n["files_here"]), (8110, 4, 10))
        self.assertEqual([(x["name"], x["bytes"]) for x in n["children"]], [("big", 8000), ("small", 100)])
        big = c.get("/api/ftools/usage/node", query_string={"path": os.path.join(d, "big")}).get_json()
        self.assertEqual(big["children"][0]["bytes"], 3000)
        self.assertEqual(big["parent"], d)
        self.assertEqual(sorted(os.walk(d)), before)
        self.assertEqual(c.get("/api/ftools/usage/node", query_string={"path": r"Z:\nowhere"}).status_code, 404)

    def test_no_delete_route(self):
        rules = [str(r) for r in app.app.url_map.iter_rules() if "/api/ftools/usage" in str(r)]
        self.assertTrue(all(any(k in r for k in ("scan", "status", "node")) for r in rules), rules)


# ═══ (c) Empty folders ═════════════════════════════════════════
class EmptyFolders(unittest.TestCase):
    def setUp(self):
        self.d = scratch("ft-empty")
        os.makedirs(os.path.join(self.d, "e1"))
        os.makedirs(os.path.join(self.d, "nest", "deeper", "deepest"))     # nested empties: one top item
        write_file(os.path.join(self.d, "full", "file.txt"))
        os.makedirs(os.path.join(self.d, "full", "empty-inside"))
        write_file(os.path.join(self.d, "hidden-only", "desktop.ini"))      # holds a file: not empty

    def scan(self):
        return c.post("/api/ftools/empty/scan", json={"path": self.d}).get_json()

    def test_finds_only_truly_empty_top_most(self):
        found = sorted(os.path.relpath(i["path"], self.d) for i in self.scan()["items"])
        self.assertEqual(found, ["e1", os.path.join("full", "empty-inside"), "nest"])
        self.assertNotIn(".", found, "the chosen root is never offered")

    def test_recycle_path_after_restore_point(self):
        items = self.scan()["items"]
        rec = []

        def fake_recycle(paths, **kw):
            rec.extend(paths)
            return {"recycled": list(paths), "errors": [], "blocked": [], "permanent": False, "message": ""}
        with FakeRP(), mock.patch.object(ft, "send_to_recycle_bin", fake_recycle), \
                mock.patch.object(ft, "has_recycle_bin", return_value=True):
            r = c.post("/api/ftools/empty/remove", json={"paths": [items[0]["path"]], "confirm": True})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(rec, [items[0]["path"]])
        self.assertTrue(r.get_json()["restore_point"]["created"])

    def test_never_removes_a_folder_that_gained_content(self):
        items = {os.path.basename(i["path"]): i["path"] for i in self.scan()["items"]}
        write_file(os.path.join(items["nest"], "deeper", "new.txt"))        # appeared after the scan
        with FakeRP(), mock.patch.object(ft, "send_to_recycle_bin") as rb, \
                mock.patch.object(ft, "has_recycle_bin", return_value=False):
            r = c.post("/api/ftools/empty/remove", json={"paths": [items["nest"]], "confirm": True,
                                                         "allow_permanent": True}).get_json()
        rb.assert_not_called()
        self.assertEqual(r["removed"], [])
        self.assertIn("not empty", r["blocked"][0]["reason"])
        self.assertTrue(os.path.isfile(os.path.join(items["nest"], "deeper", "new.txt")))

    def test_no_bin_drive_needs_explicit_permanent_then_rmdir(self):
        items = {os.path.basename(i["path"]): i["path"] for i in self.scan()["items"]}
        with FakeRP(), mock.patch.object(ft, "has_recycle_bin", return_value=False):
            r = c.post("/api/ftools/empty/remove", json={"paths": [items["nest"]], "confirm": True})
            self.assertEqual((r.status_code, r.get_json()["status"]), (409, "needs_permanent"))
            self.assertTrue(os.path.isdir(items["nest"]))
            r = c.post("/api/ftools/empty/remove", json={"paths": [items["nest"]], "confirm": True,
                                                         "allow_permanent": True}).get_json()
        self.assertEqual(r["permanent"], [items["nest"]])
        self.assertFalse(os.path.exists(items["nest"]))
        self.assertTrue(os.path.isfile(os.path.join(self.d, "full", "file.txt")))

    def test_only_paths_from_the_scan(self):
        self.scan()
        other = scratch("ft-empty-other")
        r = c.post("/api/ftools/empty/remove", json={"paths": [other], "confirm": True}).get_json()
        self.assertIn("last scan", r["blocked"][0]["reason"])
        self.assertTrue(os.path.isdir(other))
        self.assertEqual(c.post("/api/ftools/empty/remove", json={"paths": [other]}).status_code, 400)

    def test_rmdir_tree_cannot_remove_content(self):
        d = scratch("ft-rmdir")
        write_file(os.path.join(d, "a", "b", "keep.txt"))
        with self.assertRaises(OSError):
            ft._rmdir_tree(os.path.join(d, "a"))
        self.assertTrue(os.path.isfile(os.path.join(d, "a", "b", "keep.txt")))


# ═══ (d) Shredder ══════════════════════════════════════════════
class Shredder(unittest.TestCase):
    def test_verbatim_warning(self):
        self.assertEqual(ft.SHRED_WARNING, "This permanently destroys the file. It cannot be recovered, "
                                           "and it does NOT go to the Recycle Bin.")
        page = c.get("/app").get_data(as_text=True)
        self.assertIn(ft.SHRED_WARNING, page)

    def test_shred_overwrites_then_deletes_one_file(self):
        d = scratch("ft-shred")
        target = write_file(os.path.join(d, "secret.txt"), content=b"top secret " * 100)
        neighbour = write_file(os.path.join(d, "keep.txt"), content=b"keep")
        writes = []
        real_open = open

        def spy_open(path, mode="r", *a, **kw):
            fh = real_open(path, mode, *a, **kw)
            if "r+b" in mode:
                orig = fh.write
                fh.write = lambda b: (writes.append(bytes(b)), orig(b))[1]
            return fh
        chk = c.post("/api/ftools/shred/check", json={"path": target}).get_json()
        self.assertEqual((chk["name"], chk["warning"]), ("secret.txt", ft.SHRED_WARNING))
        self.assertEqual(c.post("/api/ftools/shred", json={"path": target, "confirm_name": "secret.txt"}).status_code,
                         400, "needs confirm")
        self.assertEqual(c.post("/api/ftools/shred", json={"path": target, "confirm": True,
                                                           "confirm_name": "wrong"}).status_code, 400)
        self.assertTrue(os.path.exists(target))
        with mock.patch("builtins.open", spy_open):
            r = c.post("/api/ftools/shred", json={"path": target, "confirm": True, "confirm_name": "secret.txt"})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertFalse(os.path.exists(target))
        self.assertEqual(names(d), ["keep.txt"], "only the chosen file; its name is gone too")
        self.assertEqual(sum(len(w) for w in writes), 1100, "every byte overwritten")
        self.assertNotIn(b"top secret", b"".join(writes))
        self.assertTrue(os.path.isfile(neighbour))

    def test_refusals(self):
        d = scratch("ft-shred-no")
        sysroot = os.environ.get("SystemRoot", r"C:\Windows")
        for path, why in ((d, "folder"), (os.path.join(sysroot, "notepad.exe"), "system"),
                          (os.path.join(d, "missing.txt"), "not found"), ("relative.txt", "Choose")):
            ok, msg = ft.shred_check(path)
            self.assertFalse(ok, path)
        with mock.patch.object(ft, "is_cloud_sync_path", return_value=(True, "OneDrive")):
            ok, msg = ft.shred_check(write_file(os.path.join(d, "a.txt")))
        self.assertFalse(ok)
        self.assertIn("cloud", msg)
        self.assertTrue(os.path.exists(os.path.join(d, "a.txt")))


if __name__ == "__main__":
    unittest.main()
