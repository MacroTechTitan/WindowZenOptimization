"""System Cleaner target for the app's own git-ignored .scratch folder.

Every test builds a throwaway git working tree in a temp folder; the real
checkout's .scratch is never cleaned here.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from cleaners import targets
from core.state import BASE_DIR

HAS_GIT = shutil.which("git") is not None


def _write(path, data=b"x" * 1000):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _junction(link, target):
    if os.name != "nt":
        os.symlink(target, link, target_is_directory=True)
        return True
    r = subprocess.run(["cmd", "/c", "mklink", "/J", link, target], capture_output=True)
    return r.returncode == 0 and os.path.isdir(link)


@unittest.skipUnless(HAS_GIT, "git not installed")
class AppScratchTargetTests(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="wz-scratch-test-")
        self.root = os.path.join(self.base, "app")
        self.outside = os.path.join(self.base, "outside")
        os.makedirs(self.root)
        os.makedirs(self.outside)
        subprocess.run(["git", "init", "-q", self.root], check=True)
        with open(os.path.join(self.root, ".gitignore"), "w") as f:
            f.write(".scratch/\n")
        _write(os.path.join(self.root, "app.py"), b"print('app')\n")
        subprocess.run(["git", "-C", self.root, "add", ".gitignore", "app.py"], check=True)
        self.scratch = os.path.join(self.root, ".scratch")
        _write(os.path.join(self.scratch, "v15", "a.bin"))
        _write(os.path.join(self.scratch, "live", "deep", "b.bin"))
        _write(os.path.join(self.scratch, "ui-shot.png"))
        _write(os.path.join(self.outside, "keep.txt"))

    def tearDown(self):
        # Remove junctions first so rmtree can never walk through one.
        for dirpath, dirs, _files in os.walk(self.base):
            for d in list(dirs):
                p = os.path.join(dirpath, d)
                if targets._is_link(p):
                    os.rmdir(p) if os.name == "nt" else os.unlink(p)
                    dirs.remove(d)
        shutil.rmtree(self.base, ignore_errors=True)

    def _target(self):
        t = dict(targets.APP_SCRATCH_TARGET)
        t["paths_fn"] = lambda: targets.app_scratch_paths(self.root)
        t["contain_in"] = lambda: self.root
        return t

    def _clean(self):
        t = self._target()
        # Only this target in the table: the temp folder sits under %TEMP%,
        # which the real user_temp target would otherwise allow.
        with mock.patch.object(targets, "get_active_targets", return_value={"app_scratch": t}):
            stats = {}
            count, size = targets.clean_target("app_scratch", t, stats=stats)
        return count, size, stats

    # (a) the .scratch target is matched, scanned and cleaned with real bytes
    def test_scratch_matched_and_cleaned(self):
        self.assertEqual(targets.app_scratch_paths(self.root), [self.scratch])
        count, size = targets.scan_target("app_scratch", self._target())
        self.assertEqual((count, size), (3, 3000))
        cleaned, freed, _ = self._clean()
        self.assertEqual((cleaned, freed), (3, 3000))
        self.assertTrue(os.path.isdir(self.scratch))
        self.assertEqual(os.listdir(self.scratch), [])
        for keep in (".gitignore", "app.py"):
            self.assertTrue(os.path.isfile(os.path.join(self.root, keep)))

    def test_registered_in_clean_targets_with_setting(self):
        from core.config import DEFAULT_SETTINGS
        self.assertIs(targets.CLEAN_TARGETS["app_scratch"], targets.APP_SCRATCH_TARGET)
        self.assertIn("clean_app_scratch", DEFAULT_SETTINGS)

    # (b) a git-tracked path is never matched
    def test_tracked_file_folder_is_never_matched(self):
        tracked = os.path.join(self.scratch, "fixtures", "golden.json")
        _write(tracked)
        subprocess.run(["git", "-C", self.root, "add", "-f", tracked], check=True)
        paths = targets.app_scratch_paths(self.root)
        self.assertNotIn(self.scratch, paths)
        self.assertNotIn(os.path.join(self.scratch, "fixtures"), paths)
        self.assertEqual(sorted(paths), sorted([os.path.join(self.scratch, "live"),
                                                os.path.join(self.scratch, "v15")]))
        self._clean()
        self.assertTrue(os.path.isfile(tracked))
        self.assertTrue(os.path.isfile(os.path.join(self.scratch, "ui-shot.png")))
        self.assertFalse(os.path.exists(os.path.join(self.scratch, "v15", "a.bin")))

    def test_not_ignored_means_no_match(self):
        os.remove(os.path.join(self.root, ".gitignore"))
        subprocess.run(["git", "-C", self.root, "rm", "-q", "--cached", ".gitignore"], check=True)
        self.assertEqual(targets.app_scratch_paths(self.root), [])

    def test_not_a_git_tree_means_no_match(self):
        shutil.rmtree(os.path.join(self.root, ".git"), ignore_errors=True)
        self.assertEqual(targets.app_scratch_paths(self.root), [])

    def test_git_unavailable_means_no_match(self):
        with mock.patch.object(targets, "_git", return_value=None):
            self.assertEqual(targets.app_scratch_paths(self.root), [])

    # (c) nothing outside the app root is matched or deleted
    def test_scratch_junction_out_of_root_is_refused(self):
        shutil.rmtree(self.scratch)
        if not _junction(self.scratch, self.outside):
            self.skipTest("cannot create a junction here")
        self.assertEqual(targets.app_scratch_paths(self.root), [])
        self._clean()
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "keep.txt")))

    def test_junction_inside_scratch_is_not_followed(self):
        link = os.path.join(self.scratch, "v15", "escape")
        if not _junction(link, self.outside):
            self.skipTest("cannot create a junction here")
        cleaned, freed, _ = self._clean()
        self.assertEqual((cleaned, freed), (3, 3000))
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "keep.txt")))

    def test_only_paths_inside_the_app_root(self):
        # A folder named .scratch elsewhere is not this app's.
        _write(os.path.join(self.outside, ".scratch", "x.bin"))
        for p in targets.app_scratch_paths(self.root):
            self.assertTrue(targets._within(p, self.root), p)
        real = os.path.join(BASE_DIR, ".scratch")
        for p in targets.app_scratch_paths():          # the real checkout
            self.assertIn(os.path.normcase(real),
                          (os.path.normcase(p), os.path.normcase(os.path.dirname(p))), p)

    def test_permanent_delete_refuses_outside_paths(self):
        t = self._target()
        # Only this target in the table: the temp folder sits under %TEMP%,
        # which the real user_temp target would otherwise allow.
        with mock.patch.object(targets, "get_active_targets", return_value={"app_scratch": t}):
            with self.assertRaises(targets.PermanentDeleteRefused):
                targets.permanent_delete(os.path.join(self.outside, "keep.txt"))
            with self.assertRaises(targets.PermanentDeleteRefused):
                targets.permanent_delete(os.path.join(self.root, "app.py"))
        self.assertTrue(os.path.isfile(os.path.join(self.root, "app.py")))


if __name__ == "__main__":
    unittest.main()
