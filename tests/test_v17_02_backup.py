"""v1.7 #2 Backup: COPY ONLY. Proves no /MIR, /PURGE, /MOV or /MOVE is ever
issued, and that a file removed from the source is NOT removed from the
destination. Real robocopy runs only against .scratch folders this test made."""
import io
import os
import re
import string
import time
import unittest
from unittest import mock

import app
from tests.aiw_support import scratch, write_file
from cleaners import maintenance
from core import backup
from core.state import IS_WINDOWS

c = app.app.test_client()
FORBIDDEN_RE = re.compile(r"^/(MIR|PURGE|MOV|MOVE)(:|$)", re.I)


def forbidden_in(args):
    return [a for a in args if FORBIDDEN_RE.match(str(a))]


class FakePopen:
    """Records every command; answers with a canned robocopy listing."""
    calls = []

    def __init__(self, args, **kw):
        FakePopen.calls.append(list(args))
        self.stdout = io.StringIO(
            "\t\t\t       10\tC:\\src\\a.txt\n"
            "------------------------------------------------------------------------------\n"
            "               Total    Copied   Skipped  Mismatch    FAILED    Extras\n"
            "    Dirs :         1         0         1         0         0         0\n"
            "   Files :         3         1         2         0         0         4\n"
            "   Bytes :        30        10        20         0         0        99\n")

    def wait(self):
        return 1


def fake_execute(source, dest, preview, on_file=None):
    return backup.execute(source, dest, preview, on_file, popen=FakePopen)


def unused_drive():
    for letter in reversed(string.ascii_uppercase):
        if not os.path.exists(f"{letter}:\\"):
            return f"{letter}:\\"
    return None


def tree(root):
    out = {}
    for dirpath, _, files in os.walk(root):
        for f in files:
            p = os.path.join(dirpath, f)
            with open(p, "rb") as fh:
                out[os.path.relpath(p, root)] = fh.read()
    return out


class CommandIsCopyOnly(unittest.TestCase):
    def test_built_commands_never_delete_or_move(self):
        for preview in (True, False):
            args = backup.build_command(r"C:\src", r"D:\dst", preview)
            self.assertEqual(forbidden_in(args), [])
            self.assertTrue(args[0].lower().endswith("robocopy.exe"))
            for must in ("/E", "/XX", "/XO", "/XJ"):
                self.assertIn(must, args)
            self.assertEqual("/L" in args, preview, "preview is list-only; the real copy is not")

    def test_guard_refuses_every_delete_or_move_switch(self):
        base = ["robocopy.exe", "a", "b"]
        for bad in ("/MIR", "/mir", "/PURGE", "/MOV", "/MOVE", "/move", "/CREATE", "/IS", "/XF"):
            with self.assertRaises(backup.NotCopyOnly, msg=bad):
                backup.assert_copy_only(base + ["/E", bad])
        self.assertTrue(set(backup.FORBIDDEN).isdisjoint(backup.ALLOWED))

    def test_every_issued_command_is_copy_only(self):
        """Preview, confirmed copy and the scheduled run: record all argv."""
        src = scratch("bk-fake-src")
        write_file(os.path.join(src, "a.txt"))
        dst = os.path.join(scratch("bk-fake-dst"), "out")
        FakePopen.calls = []
        p = backup.preview(src, dst, run=fake_execute)
        self.assertEqual(p["status"], "ok")
        self.assertEqual((p["files"], p["bytes"], p["skipped"]), (1, 10, 2))
        r = backup.start(src, dst, p["preview_id"], run=fake_execute, background=False)
        self.assertEqual(r["status"], "ok")
        with mock.patch.object(backup, "load_job", return_value={"source": src, "dest": dst}):
            ok, _ = backup.run_scheduled(run=fake_execute)
        self.assertTrue(ok)
        self.assertEqual(len(FakePopen.calls), 3)
        for args in FakePopen.calls:
            self.assertEqual(forbidden_in(args), [], args)
            backup.assert_copy_only(args)
        self.assertIn("/L", FakePopen.calls[0])
        self.assertNotIn("/L", FakePopen.calls[1])
        self.assertNotIn("/L", FakePopen.calls[2])

    def test_source_has_no_delete_or_move_switch_literal_outside_forbidden(self):
        """No other place in the module spells a delete/move switch."""
        with open(backup.__file__, encoding="utf-8") as f:
            code = f.read()
        body = code.split("FORBIDDEN = (", 1)[1].split(")", 1)[1]
        self.assertIsNone(re.search(r'"/(MIR|PURGE|MOVE?)"', body, re.I))
        self.assertNotIn("os.remove", code)
        self.assertNotIn("rmtree", code)
        self.assertNotIn("unlink", code)


@unittest.skipUnless(IS_WINDOWS and os.path.exists(backup.robocopy_exe()), "needs Windows robocopy")
class RealRobocopy(unittest.TestCase):
    def setUp(self):
        self.src = scratch("bk-real-src")
        self.dst = os.path.join(scratch("bk-real-dst"), "backup")
        write_file(os.path.join(self.src, "a.txt"), content=b"version 1")
        write_file(os.path.join(self.src, "sub dir", "b.txt"), content=b"bravo")
        write_file(os.path.join(self.dst, "only-at-destination.txt"), content=b"keep me")

    def backup_now(self):
        p = backup.preview(self.src, self.dst)
        self.assertEqual(p["status"], "ok", p.get("message"))
        if not p["files"]:
            return p
        r = backup.start(self.src, self.dst, p["preview_id"], background=False)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(backup.job()["status"], "complete", backup.job().get("message"))
        return p

    def test_preview_copies_nothing(self):
        p = backup.preview(self.src, self.dst)
        self.assertEqual((p["status"], p["files"]), ("ok", 2))
        self.assertEqual(sorted(x["path"].rsplit("\\", 1)[1] for x in p["sample"]), ["a.txt", "b.txt"])
        self.assertEqual(tree(self.dst), {"only-at-destination.txt": b"keep me"})

    def test_removed_from_source_is_not_removed_from_destination(self):
        self.backup_now()
        self.assertEqual(tree(self.dst), {"a.txt": b"version 1", os.path.join("sub dir", "b.txt"): b"bravo",
                                          "only-at-destination.txt": b"keep me"})
        self.assertEqual(set(tree(self.src)), {"a.txt", os.path.join("sub dir", "b.txt")},
                         "the source is copied, never moved")
        # Remove a file from the SOURCE (our own scratch file) and change another.
        os.remove(os.path.join(self.src, "sub dir", "b.txt"))
        a = os.path.join(self.src, "a.txt")
        write_file(a, content=b"version 2 longer")
        later = time.time() + 10
        os.utime(a, (later, later))
        p = self.backup_now()
        self.assertEqual(p["files"], 1, "only the changed file is copied")
        self.assertEqual(tree(self.dst), {
            "a.txt": b"version 2 longer",
            os.path.join("sub dir", "b.txt"): b"bravo",              # still there
            "only-at-destination.txt": b"keep me",                    # never touched
        })
        self.assertEqual(backup.job()["result"]["files"], 1)

    def test_newer_destination_copy_is_not_replaced(self):
        self.backup_now()
        dst_a = os.path.join(self.dst, "a.txt")
        write_file(dst_a, content=b"edited in the backup")
        later = time.time() + 60
        os.utime(dst_a, (later, later))
        p = backup.preview(self.src, self.dst)
        self.assertEqual(p["files"], 0)
        self.assertEqual(tree(self.dst)["a.txt"], b"edited in the backup")


class Gates(unittest.TestCase):
    def test_copy_needs_a_matching_fresh_preview(self):
        src = scratch("bk-gate-src")
        dst = os.path.join(scratch("bk-gate-dst"), "out")
        self.assertEqual(backup.start(src, dst, None, run=fake_execute)["status"], "error")
        p = backup.preview(src, dst, run=fake_execute)
        self.assertEqual(backup.start(src, dst, "wrong", run=fake_execute)["status"], "error")
        other = scratch("bk-gate-other")
        self.assertEqual(backup.start(src, other, p["preview_id"], run=fake_execute)["status"], "error")
        with mock.patch.object(backup.time, "time", return_value=time.time() + backup.PREVIEW_TTL + 5):
            self.assertEqual(backup.start(src, dst, p["preview_id"], run=fake_execute)["status"], "error")

    def test_route_requires_confirm(self):
        r = c.post("/api/backup/start", json={"source": "x", "dest": "y", "preview_id": "z"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("Confirmation", r.get_json()["message"])

    def test_validation(self):
        src = scratch("bk-val")
        ok = lambda s, d: backup.validate(s, d)[0]
        self.assertFalse(ok(src, os.path.join(src, "inner")), "destination inside the source")
        self.assertFalse(ok(os.path.join(src), os.path.dirname(src)), "source inside the destination")
        self.assertFalse(ok(src, os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "bk")))
        self.assertFalse(ok(os.path.join(src, "missing"), r"D:\x"))
        self.assertFalse(ok(src, "relative"))
        drive = unused_drive()
        if drive:
            good, msg, _, _ = backup.validate(src, drive + "Backup")
            self.assertFalse(good)
            self.assertIn("not reachable", msg)
            self.assertIn("Nothing was copied", msg)

    def test_errors_are_reported_by_reason(self):
        out = backup.parse([
            "2026/12/25 10:00:00 ERROR 5 (0x00000005) Copying File C:\\src\\locked.txt\n",
            "Access is denied.\n",
            "\t\t\t       10\tC:\\src\\a.txt\n"])
        self.assertEqual(out["errors"][0]["error"], "permission denied")
        self.assertEqual(out["errors"][0]["path"], "C:\\src\\locked.txt")
        self.assertEqual(out["files"], [("C:\\src\\a.txt", 10)])


class Labels(unittest.TestCase):
    def test_honest_label_never_sync(self):
        d = c.get("/api/backup").get_json()
        self.assertEqual(d["label"], "Backup (one-way copy)")
        self.assertIn("never deletes anything, here or at the destination", d["description"])
        page = c.get("/app").get_data(as_text=True)
        section = page.split('id="page-tk-backup"', 1)[1].split('<div class="page"', 1)[0]
        self.assertIn("It never deletes anything, here or at the destination.", section)
        self.assertNotRegex(section.lower(), r"\bsync")
        self.assertNotRegex(maintenance.ACTIONS["backup"][0].lower() + maintenance.ACTIONS["backup"][1].lower(),
                            r"\bsync")

    def test_schedule_is_opt_in_and_needs_a_saved_backup(self):
        with mock.patch.object(backup, "load_job", return_value=None), \
                mock.patch.object(maintenance, "unavailable", return_value=""):
            r = maintenance.create(["backup"], "weekly", "Friday", "09:30")
        self.assertEqual(r["status"], "error")
        self.assertIn("Save a backup", r["message"])
        with mock.patch.object(backup, "load_job", return_value=None):
            self.assertEqual(backup.run_scheduled(run=fake_execute)[0], False)


if __name__ == "__main__":
    unittest.main()
