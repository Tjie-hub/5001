#!/usr/bin/env python3
"""Daily prune of stale Claude Code temp folders (2026-12-10).

Why: /tmp is a RAM tmpfs with a per-user quota (systemd sets it to 80% of the
mount: 2931 MB here) and is only wiped at reboot; systemd-tmpfiles' 10-day age
rule is far too slow. On 2026-12-10 one old Claude Code session's folder under
/tmp/claude-1000/s had grown to 1.4 GB, and together with the other /tmp users
that filled the quota: every write failed with EDQUOT, Claude Code shells lost
their output, and pytest failed with fake "disk I/O error"s.

Claude Code now writes to CLAUDE_CODE_TMPDIR=~/.cache/claude-tmp (home SSD, no
quota; set in ~/.bashrc and ~/.config/environment.d/claude.conf). This job keeps
both places bounded: a session folder is removed once nothing inside it has
changed for MAX_AGE_DAYS.

A unit is one directory two levels below a root: s/<session> (scratchpads) or
<project>/<session-uuid> (background-task output). Units that are symlinks or
not owned by this user are skipped, and symlinks inside a unit are removed as
links, never followed. Read-only directories inside a unit (the release tests
leave some) are made writable first, since a plain rm -rf fails on them.

Run daily via deploy/systemd/idx-claude-tmp-prune.timer through cron_wrap.sh.
Use --dry-run to see what would go.
"""
from __future__ import annotations

import argparse
import os
import shutil
import stat
import sys
import time
from pathlib import Path

MAX_AGE_DAYS = 3
DEFAULT_TMPDIR = "~/.cache/claude-tmp"
MB = 1024 ** 2


def claude_roots(uid=None, tmpdir=None):
    """The Claude Code temp roots: /tmp/claude-<uid> (the default, still used by
    any session started without CLAUDE_CODE_TMPDIR) and the configured tmpdir,
    preferring its claude-<uid> subfolder if Claude Code nests one there."""
    uid = os.getuid() if uid is None else uid
    base = Path(os.path.expanduser(
        tmpdir or os.environ.get("CLAUDE_CODE_TMPDIR") or DEFAULT_TMPDIR))
    nested = base / f"claude-{uid}"
    return [Path("/tmp") / f"claude-{uid}", nested if nested.is_dir() else base]


def _newest_mtime(path):
    newest = os.lstat(path).st_mtime
    for dirpath, dirnames, filenames in os.walk(path):  # never follows symlinks
        for name in dirnames + filenames:
            try:
                newest = max(newest, os.lstat(os.path.join(dirpath, name)).st_mtime)
            except OSError:
                pass
    return newest


def _size(path):
    total = 0
    for dirpath, _dirnames, filenames in os.walk(path):
        for name in filenames:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                pass
    return total


def _remove(path):
    def make_writable_and_retry(func, p, _exc):
        parent = os.path.dirname(p)
        for d in (parent, p):
            try:
                if not os.path.islink(d) and os.path.isdir(d):
                    os.chmod(d, os.lstat(d).st_mode | stat.S_IRWXU)
            except OSError:
                pass
        func(p)

    for dirpath, _dirnames, _filenames in os.walk(path):
        try:
            os.chmod(dirpath, os.lstat(dirpath).st_mode | stat.S_IRWXU)
        except OSError:
            pass
    shutil.rmtree(path, onexc=make_writable_and_retry)


def _units(root):
    for d1 in sorted(root.iterdir()):
        if d1.is_symlink() or not d1.is_dir():
            continue
        for d2 in sorted(d1.iterdir()):
            yield d2


def prune(root, max_age_days=MAX_AGE_DAYS, now=None, dry_run=False, uid=None):
    """Remove units under `root` with nothing newer than max_age_days.
    Returns {"removed": [(path, bytes)], "kept": n, "errors": [(path, msg)]}."""
    res = {"removed": [], "kept": 0, "errors": []}
    root = Path(root)
    if not root.is_dir():
        return res
    now = time.time() if now is None else now
    uid = os.getuid() if uid is None else uid
    cutoff = now - max_age_days * 86400
    for unit in _units(root):
        try:
            st = os.lstat(unit)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode) or st.st_uid != uid:
                continue
            if _newest_mtime(unit) >= cutoff:
                res["kept"] += 1
                continue
            size = _size(unit)
            if not dry_run:
                _remove(unit)
            res["removed"].append((str(unit), size))
        except OSError as e:
            res["errors"].append((str(unit), str(e)))
    return res


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--days", type=float, default=MAX_AGE_DAYS,
                   help=f"remove sessions idle this many days (default {MAX_AGE_DAYS})")
    p.add_argument("--dry-run", action="store_true", help="list, remove nothing")
    a = p.parse_args(argv)

    verb = "would remove" if a.dry_run else "removed"
    errors = 0
    for root in claude_roots():
        res = prune(root, a.days, dry_run=a.dry_run)
        freed = sum(b for _, b in res["removed"])
        print(f"{root}: {verb} {len(res['removed'])} session folder(s), "
              f"{freed / MB:.0f} MB; kept {res['kept']}")
        # Most session folders are empty; list only the largest so the daily
        # log stays readable (the first run cleared 521 of them).
        for path, b in sorted(res["removed"], key=lambda r: -r[1])[:10]:
            print(f"  {verb} {path} ({b / MB:.1f} MB)")
        for path, msg in res["errors"]:
            print(f"  ERROR {path}: {msg}", file=sys.stderr)
        errors += len(res["errors"])
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
