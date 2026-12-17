"""v1.5.1: no cleaner deletes through a junction or symlink.

os.walk and glob's recursive "**" both enter Windows junctions. A junction
inside a cleanup location (%TEMP%, a browser cache, a package cache) would
otherwise lead a deleter to whatever it points at. Covered here:
  * cleaners.targets      System Cleaner: folder targets and pattern targets
  * cleaners.deepclean    permanent_delete, shared by Deep Clean's regenerable
                          and system targets, Compute Caches and AI Storage
                          package caches; and its pattern collection.
Every test works in a throwaway temp folder.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from core import linksafe


def _write(path, data=b"x" * 100):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _junction(link, target):
    if os.name != "nt":
        os.symlink(target, link, target_is_directory=True)
        return True
    r = subprocess.run(["cmd", "/c", "mklink", "/J", link, target], capture_output=True)
    return r.returncode == 0 and os.path.isdir(link)


class JunctionSafety(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="wz-junction-test-")
        self.root = os.path.join(self.base, "cache")
        self.outside = os.path.join(self.base, "outside")
        _write(os.path.join(self.root, "inside.tmp"))
        _write(os.path.join(self.root, "sub", "deep.tmp"))
        self.victims = [os.path.join(self.outside, "keep.txt"),
                        os.path.join(self.outside, "thumbcache_99.db"),
                        os.path.join(self.outside, "nested", "keep2.txt")]
        for v in self.victims:
            _write(v)
        self.link = os.path.join(self.root, "sub", "escape")
        if not _junction(self.link, self.outside):
            self.skipTest("cannot create a junction here")
        self.allow = [os.path.normcase(os.path.abspath(self.root))]

    def tearDown(self):
        for dirpath, dirs, _files in os.walk(self.base):
            for d in list(dirs):
                p = os.path.join(dirpath, d)
                if linksafe.is_link(p):
                    os.rmdir(p) if os.name == "nt" else os.unlink(p)
                    dirs.remove(d)
        shutil.rmtree(self.base, ignore_errors=True)

    def _victims_intact(self):
        for v in self.victims:
            self.assertTrue(os.path.isfile(v), f"deleted through a link: {v}")

    def test_os_walk_really_follows_junctions(self):
        # Guards the premise: if this ever stops being true the helpers are
        # merely redundant, never wrong.
        walked = [d for d, _s, _f in os.walk(self.root)]
        self.assertIn(self.link, walked)

    def test_helpers_never_enter_the_link(self):
        walked = [d for d, _s, _f in linksafe.walk_no_links(self.root)]
        self.assertNotIn(self.link, walked)
        self.assertFalse(any(d.startswith(self.link) for d in walked))
        self.assertEqual(linksafe.glob_no_links(self.root, "thumbcache_*.db"), [])
        self.assertEqual(linksafe.tree_size(self.root), (2, 200))

    def test_deepclean_permanent_delete_folder_with_junction_inside(self):
        from cleaners import deepclean
        deleted, freed = deepclean.permanent_delete(os.path.join(self.root, "sub"), self.allow)
        self.assertTrue(deleted)
        self.assertEqual(freed, 100)
        self.assertFalse(os.path.exists(os.path.join(self.root, "sub", "deep.tmp")))
        self._victims_intact()

    def test_deepclean_permanent_delete_on_the_junction_itself(self):
        from cleaners import deepclean
        deleted, freed = deepclean.permanent_delete(self.link, self.allow)
        self.assertEqual((deleted, freed), (True, 0))
        self.assertFalse(os.path.lexists(self.link))
        self._victims_intact()

    def test_deepclean_patterns_do_not_follow_links(self):
        from cleaners import deepclean
        _write(os.path.join(self.root, "thumbcache_1.db"))
        target = {"mode": "patterns", "paths_fn": lambda: [self.root],
                  "file_patterns": ["thumbcache_*.db"]}
        found = deepclean._collect_paths("thumbs", target)
        self.assertEqual(found, [os.path.join(self.root, "thumbcache_1.db")])

    def test_system_cleaner_folder_target(self):
        from cleaners import targets
        t = {"label": "T", "description": "", "paths_fn": lambda: [self.root],
             "setting": "x", "safe_level": "safe"}
        with mock.patch.object(targets, "get_active_targets", return_value={"t": t}):
            self.assertEqual(targets.scan_target("t", t), (2, 200))
            count, size = targets.clean_target("t", t)
        self.assertEqual((count, size), (2, 200))
        self._victims_intact()
        self.assertTrue(os.path.lexists(self.link))     # links are left, not removed

    def test_system_cleaner_pattern_target(self):
        from cleaners import targets
        _write(os.path.join(self.root, "thumbcache_1.db"))
        t = {"label": "T", "description": "", "paths_fn": lambda: [self.root],
             "setting": "x", "safe_level": "safe", "file_patterns": ["thumbcache_*.db"]}
        with mock.patch.object(targets, "get_active_targets", return_value={"t": t}):
            self.assertEqual(targets.scan_target("t", t), (1, 100))
            count, size = targets.clean_target("t", t)
        self.assertEqual((count, size), (1, 100))
        self._victims_intact()

    def test_no_cleaner_walks_with_os_walk_or_recursive_glob(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for rel in ("cleaners/targets.py", "cleaners/deepclean.py", "cleaners/compute_cache.py",
                    "cleaners/ai_storage.py"):
            with open(os.path.join(here, rel), encoding="utf-8") as f:
                src = f.read()
            self.assertNotIn("os.walk(", src, rel)
            self.assertNotIn("recursive=True", src, rel)


if __name__ == "__main__":
    unittest.main()
