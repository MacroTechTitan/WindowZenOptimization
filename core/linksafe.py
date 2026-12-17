"""Folder walking that never goes through a link.

On Windows, os.walk and glob's recursive "**" both enter junctions (a
junction is not a symlink to os.path.islink), so a junction inside a cleanup
location would lead a deleter to whatever the junction points at. Every
cleaner that deletes inside a folder tree walks it with these helpers.
"""
import fnmatch
import os


def is_link(path):
    """Symlink OR junction. Treated as a link when it cannot be told."""
    try:
        return os.path.islink(path) or bool(getattr(os.path, "isjunction", lambda _p: False)(path))
    except (OSError, ValueError):
        return True


def walk_no_links(top):
    """Like os.walk(top, topdown=False), but never enters a symlink or junction.

    Links are left out of both the folder and file lists, so a walk can neither
    leave ``top`` through one nor remove one by accident."""
    try:
        entries = list(os.scandir(top))
    except OSError:
        return
    dirs, files = [], []
    for e in entries:
        if is_link(e.path):
            continue
        try:
            if e.is_dir(follow_symlinks=False):
                dirs.append(e.name)
            elif e.is_file(follow_symlinks=False):
                files.append(e.name)
        except OSError:
            continue
    for d in dirs:
        yield from walk_no_links(os.path.join(top, d))
    yield top, dirs, files


def glob_no_links(base, pattern):
    """Files under ``base`` (any depth) whose name matches ``pattern`` — the
    same files as glob(base/**/pattern, recursive=True), without entering
    links. Matching is case-insensitive on Windows, as glob's is."""
    if is_link(base):
        return []
    return [os.path.join(dirpath, f)
            for dirpath, _dirs, files in walk_no_links(base)
            for f in files if fnmatch.fnmatch(f, pattern)]


def tree_size(path):
    """(file count, bytes) under ``path``, never through a link."""
    count = size = 0
    for dirpath, _dirs, files in walk_no_links(path):
        for f in files:
            try:
                size += os.path.getsize(os.path.join(dirpath, f))
                count += 1
            except OSError:
                pass
    return count, size
