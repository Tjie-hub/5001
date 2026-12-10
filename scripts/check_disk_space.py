#!/usr/bin/env python3
"""Hourly disk-space guard (2026-10-13).

On 2026-10-10..12 the SSD was at 99% and three nightly backups failed with
"database or disk is full" before anyone noticed. This warns early instead:
85% used -> warning, 90% -> critical, each at most once per day per mount
(the dedup subject carries the level, so a warning never mutes the critical).
system.disk_low is exempt from the TELEGRAM_OFF blackout.

2026-12-10: also watches /tmp, including this user's quota on it. /tmp is a
RAM tmpfs with a per-user quota (systemd sets it to 80% of the mount: 2931 MB
here). It filled that day while df still showed 733 MB free, so a mount-%
check alone stayed silent: every write failed with EDQUOT ("Disk quota
exceeded"), Claude Code shells lost their output and pytest failed with fake
"disk I/O error"s. The quota is read straight from the kernel (quotactl_fd),
because df does not show it.

Run hourly via deploy/systemd/idx-disk-guard.timer through cron_wrap.sh.
"""
import os
import platform
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.telegram import send_telegram  # noqa: E402

WARN_PCT = 85
CRIT_PCT = 90
# Usage can jump by a GB in one session (a single Claude Code temp folder
# reached 1.4 GB), so the quota warns earlier than the mounts do.
QUOTA_WARN_PCT = 75
QUOTA_CRIT_PCT = 90
GB = 1024 ** 3

PATHS = ("/", "/tmp")
QUOTA_PATHS = ("/tmp",)

# quotactl_fd(2), Linux 5.14+. 443 on x86_64 and in the asm-generic table
# (aarch64); other arches are skipped rather than risk a wrong syscall.
_SYS_QUOTACTL_FD = {"x86_64": 443, "aarch64": 443}
_Q_GETQUOTA = 0x800007
_USRQUOTA = 0


def user_quota(path, uid=None):
    """(used_bytes, hard_limit_bytes) of this user's quota on the filesystem
    holding `path`, or None when there is no limit or it can't be read
    (no quota, other OS/arch, old kernel). Never raises: a guard that crashes
    on an unusual host is worse than one that skips a check."""
    try:
        import ctypes
        import struct
        nr = _SYS_QUOTACTL_FD.get(platform.machine())
        if nr is None:
            return None
        libc = ctypes.CDLL(None, use_errno=True)
        buf = ctypes.create_string_buffer(72)  # struct if_dqblk
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            r = libc.syscall(nr, fd, ctypes.c_uint((_Q_GETQUOTA << 8) | _USRQUOTA),
                             ctypes.c_uint(os.getuid() if uid is None else uid), buf)
        finally:
            os.close(fd)
        if r != 0:
            return None
        hard_kb, _soft_kb, used_bytes = struct.unpack("QQQ", buf.raw[:24])
        if hard_kb == 0:
            return None
        return used_bytes, hard_kb * 1024
    except Exception:
        return None


def check(paths=("/",), warn=WARN_PCT, crit=CRIT_PCT,
          usage_fn=shutil.disk_usage, send=send_telegram,
          quota_paths=(), quota_fn=None,
          quota_warn=QUOTA_WARN_PCT, quota_crit=QUOTA_CRIT_PCT):
    """Return 0 normally, 1 if a path could not be read (that is reported too).

    quota_paths is empty by default so a caller (or test) never reads the real
    host quota unless it asks to; the production run passes QUOTA_PATHS."""
    rc = 0
    for path in paths:
        try:
            u = usage_fn(path)
        except OSError as e:
            rc = 1
            send(f"🔴 DISK GUARD: cannot read usage of {path}: {e}",
                 event="system.disk_low", subject=f"{path}:unreadable")
            continue
        pct = round(100 * u.used / u.total)
        if pct < warn:
            continue
        level = "critical" if pct >= crit else "warn"
        icon = "🔴 CRITICAL" if level == "critical" else "🟠 WARNING"
        hint = " (nightly backup needs ~19 GB free)" if path == "/" else ""
        send(f"{icon} DISK {path} is {pct}% used, {u.free / GB:.1f} GB free{hint}.",
             event="system.disk_low", subject=f"{path}:{level}")

    quota_fn = quota_fn or user_quota
    for path in quota_paths:
        q = quota_fn(path)
        if q is None:
            continue
        used, hard = q
        pct = round(100 * used / hard)
        if pct < quota_warn:
            continue
        level = "critical" if pct >= quota_crit else "warn"
        icon = "🔴 CRITICAL" if level == "critical" else "🟠 WARNING"
        send(f"{icon} {path} per-user quota is {pct}% used "
             f"({used / GB:.1f} of {hard / GB:.1f} GB). When it fills, every write "
             f"there fails with 'Disk quota exceeded' (shells, pytest, Claude Code). "
             f"Run scripts/ops/prune_claude_tmp.py and check `du -sh {path}/*`.",
             event="system.disk_low", subject=f"{path}:quota:{level}")
    return rc


if __name__ == "__main__":
    sys.exit(check(PATHS, quota_paths=QUOTA_PATHS))
