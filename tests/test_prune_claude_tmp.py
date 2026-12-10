"""Daily prune of stale Claude Code temp folders (2026-12-10).

One old session's folder under /tmp/claude-1000/s grew to 1.4 GB and, with
the other /tmp users, filled the 2.9 GB per-user tmpfs quota: every write
failed with EDQUOT. The prune removes a session folder once nothing inside
it has changed for 3 days, and must never touch anything fresher, anything
behind a symlink, or anything the user doesn't own."""
import os
import stat
import time
from pathlib import Path

import scripts.ops.prune_claude_tmp as prune_mod

ROOT = Path(__file__).resolve().parents[1]
DAY = 86400


def _age(path, days, now):
    """Set mtime of path and everything under it to `days` ago."""
    t = now - days * DAY
    for dirpath, dirnames, filenames in os.walk(path, topdown=False):
        for name in filenames + [n for n in dirnames
                                 if os.path.islink(os.path.join(dirpath, n))]:
            os.utime(os.path.join(dirpath, name), (t, t), follow_symlinks=False)
        os.utime(dirpath, (t, t))


def _session(root, *parts, files=("out.txt",)):
    d = root.joinpath(*parts)
    d.mkdir(parents=True)
    for f in files:
        (d / f).write_text("x" * 100)
    return d


def test_stale_session_removed_fresh_kept(tmp_path):
    now = time.time()
    stale = _session(tmp_path, "s", "111")
    fresh = _session(tmp_path, "s", "222")
    _age(stale, 4, now)
    res = prune_mod.prune(tmp_path, max_age_days=3, now=now)
    assert not stale.exists() and fresh.exists()
    assert [p for p, _ in res["removed"]] == [str(stale)]
    assert res["removed"][0][1] == 100
    assert res["errors"] == []


def test_project_task_folders_are_units_too(tmp_path):
    now = time.time()
    task = _session(tmp_path, "-home-x-proj", "uuid-1", "tasks", files=("b1.output",))
    _age(tmp_path / "-home-x-proj" / "uuid-1", 5, now)
    prune_mod.prune(tmp_path, max_age_days=3, now=now)
    assert not task.exists()
    assert (tmp_path / "-home-x-proj").exists()  # the project folder itself stays


def test_one_fresh_file_deep_inside_keeps_the_whole_session(tmp_path):
    now = time.time()
    d = _session(tmp_path, "s", "333")
    (d / "deep").mkdir()
    (d / "deep" / "live.txt").write_text("y")
    _age(d, 10, now)
    os.utime(d / "deep" / "live.txt", (now, now))
    prune_mod.prune(tmp_path, max_age_days=3, now=now)
    assert (d / "deep" / "live.txt").exists()


def test_read_only_dirs_inside_a_stale_session_are_still_removed(tmp_path):
    """The release tests leave read-only dirs; plain rm -rf failed on them."""
    now = time.time()
    d = _session(tmp_path, "s", "444")
    ro = d / "releases" / "r1"
    ro.mkdir(parents=True)
    (ro / "release.json").write_text("{}")
    _age(d, 4, now)
    os.chmod(ro, stat.S_IRUSR | stat.S_IXUSR)
    os.chmod(d / "releases", stat.S_IRUSR | stat.S_IXUSR)
    res = prune_mod.prune(tmp_path, max_age_days=3, now=now)
    assert not d.exists() and res["errors"] == []


def test_symlink_targets_are_never_touched(tmp_path):
    now = time.time()
    outside = tmp_path / "outside"
    outside.mkdir()
    keep = outside / "keep.txt"
    keep.write_text("precious")
    root = tmp_path / "root"
    d = _session(root, "s", "555")
    (d / "link").symlink_to(outside)
    _age(d, 4, now)
    _age(outside, 4, now)
    prune_mod.prune(root, max_age_days=3, now=now)
    assert not d.exists()
    assert keep.read_text() == "precious"


def test_symlinked_unit_is_skipped(tmp_path):
    now = time.time()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "f").write_text("z")
    root = tmp_path / "root"
    (root / "s").mkdir(parents=True)
    (root / "s" / "666").symlink_to(outside)
    _age(outside, 4, now)
    prune_mod.prune(root, max_age_days=3, now=now)
    assert (outside / "f").exists()


def test_dry_run_removes_nothing(tmp_path):
    now = time.time()
    d = _session(tmp_path, "s", "777")
    _age(d, 4, now)
    res = prune_mod.prune(tmp_path, max_age_days=3, now=now, dry_run=True)
    assert d.exists() and len(res["removed"]) == 1


def test_missing_root_is_fine(tmp_path):
    res = prune_mod.prune(tmp_path / "nope", max_age_days=3)
    assert res == {"removed": [], "kept": 0, "errors": []}


def test_roots_cover_tmp_and_the_configured_tmpdir(tmp_path):
    base = tmp_path / "claude-tmp"
    base.mkdir()
    roots = prune_mod.claude_roots(uid=1000, tmpdir=str(base))
    assert roots[0] == Path("/tmp/claude-1000")
    assert roots[1] == base
    (base / "claude-1000").mkdir()
    assert prune_mod.claude_roots(uid=1000, tmpdir=str(base))[1] == base / "claude-1000"


def test_systemd_unit_pair_runs_through_cron_wrap_and_is_persistent():
    svc = (ROOT / "deploy" / "systemd" / "idx-claude-tmp-prune.service").read_text()
    tmr = (ROOT / "deploy" / "systemd" / "idx-claude-tmp-prune.timer").read_text()
    assert "cron_wrap.sh claude_tmp_prune" in svc
    assert "scripts/ops/prune_claude_tmp.py" in svc
    assert "idx-walkforward-5001" in svc
    assert "Persistent=true" in tmr
