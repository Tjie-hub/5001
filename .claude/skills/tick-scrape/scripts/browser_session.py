"""Persistent Chrome sessions for agent scripts, kept out of the repository.

Sign-in state (cookies, site storage) lives in a Chrome profile at
``~/.config/patchright-agent-profile``. It is readable only by the current
Linux user and encrypted with a key held by the OS keyring rather than the
hard-coded one Chrome otherwise falls back to.

Sign in once by hand::

    .venv/bin/python browser_session.py --login https://example.com/login

Then reuse the session from any script::

    from browser_session import get_stealth_page

    with get_stealth_page() as page:
        page.goto("https://example.com/account")
        print(page.title())
"""

from __future__ import annotations

import argparse
import json
import os
import select
import shutil
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from patchright.sync_api import BrowserContext, Page, sync_playwright
from patchright.sync_api import TimeoutError as PlaywrightTimeoutError

PROFILE_DIR = Path(os.path.expanduser("~/.config/patchright-agent-profile"))

# Patchright starts every browser with "--password-store=basic", which makes
# Chrome encrypt cookies with a key hard-coded in its source. Drop that and
# name the Secret Service backend (gnome-keyring) instead.
_DROPPED_DEFAULT_ARGS = ("--password-store=basic", "--use-mock-keychain")
_STEALTH_ARGS = ("--password-store=gnome-libsecret",)

# Chrome preferences enforced before each launch.
_ENFORCED_PREFS = {
    # Password manager off: Chrome never offers to save or fill in a site
    # password, so being signed in is carried by cookies alone.
    "credentials_enable_service": False,
    "credentials_enable_autosignin": False,
    "profile": {"password_manager_enabled": False},
    # Chrome only keeps session cookies across restarts when it is set to
    # "continue where you left off"; without it, sites that sign users in with
    # session cookies log them out every time the browser closes.
    "session": {"restore_on_startup": 1},
}


@contextmanager
def get_stealth_page(*, chromium_sandbox: bool = True, **launch_options: Any) -> Iterator[Page]:
    """Open Chrome on the saved profile and yield a single page to work with.

    Tabs restored from the previous session are closed first. The profile is
    written back to disk when the block exits. Extra keyword arguments are
    passed on to ``launch_persistent_context``.

    ``chromium_sandbox`` keeps Chrome's renderer sandbox on (Patchright
    switches it off unless asked). Turn it off only where user namespaces are
    unavailable, such as in some containers.
    """
    # Replacing any of these would move the profile back into reach of git,
    # drop the keyring, or switch off the stealth flags.
    managed = {"user_data_dir", "channel", "headless", "no_viewport", "args", "ignore_default_args"}
    if overridden := managed & launch_options.keys():
        raise TypeError(f"cannot override {', '.join(sorted(overridden))}; managed by browser_session")

    if pid := _profile_in_use():
        raise RuntimeError(f"The profile is already open in Chrome (pid {pid}); close that browser first")
    _assert_keyring_reachable()
    _prepare_profile()

    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            user_data_dir=PROFILE_DIR,
            channel="chrome",
            headless=False,
            no_viewport=True,
            chromium_sandbox=chromium_sandbox,
            args=list(_STEALTH_ARGS),
            ignore_default_args=list(_DROPPED_DEFAULT_ARGS),
            **launch_options,
        )
        try:
            *restored, page = context.pages or [context.new_page()]
            for tab in restored:
                tab.close()
            yield page
        finally:
            context.close()


def login(url: str) -> None:
    """Open ``url`` and keep Chrome up until the user has signed in by hand."""
    if "://" not in url:
        url = f"https://{url}"
    with get_stealth_page() as page:
        page.goto(url, wait_until="commit")
        finish = "press Enter here or close the Chrome window" if sys.stdin.isatty() else "close the Chrome window"
        print(f"Sign in and finish any 2FA in Chrome, then {finish}.", flush=True)
        _wait_for_user(page.context)
    print(f"Session saved in {PROFILE_DIR}")


def _wait_for_user(context: BrowserContext) -> None:
    """Return once Enter arrives on the terminal or the last Chrome tab is closed."""
    terminal = [sys.stdin] if sys.stdin.isatty() else []
    while True:
        try:
            # Waiting through Playwright (rather than sleeping) is what lets it
            # notice a Chrome window that the user has just closed.
            context.wait_for_event("close", timeout=500)
            return
        except PlaywrightTimeoutError:
            pass
        if terminal and select.select(terminal, [], [], 0)[0]:
            if sys.stdin.readline():
                return
            terminal.clear()  # stdin is finished; only closing Chrome can end the wait now


def _profile_in_use() -> int | None:
    """PID of the Chrome process that has the profile open, if there is one."""
    try:
        pid = int(os.readlink(PROFILE_DIR / "SingletonLock").rsplit("-", 1)[1])
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
    except (OSError, ValueError):
        return None  # no lock, or one left behind by a crashed or killed run
    if str(PROFILE_DIR).encode() not in cmdline:
        return None  # the PID has since been reused by something else
    return pid


def _assert_keyring_reachable() -> None:
    """Fail before Chrome starts unless the OS keyring answers on the session bus.

    Chrome does not complain when it cannot reach the keyring: it silently
    encrypts the profile with the hard-coded key instead.
    """
    if not shutil.which("busctl"):
        return
    probe = subprocess.run(
        ["busctl", "--user", "status", "org.freedesktop.secrets"],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode != 0:
        raise RuntimeError(
            "No Secret Service keyring is reachable from this session, so Chrome would "
            "fall back to a hard-coded encryption key. Run this where gnome-keyring is "
            f"available (a desktop login session).\n{probe.stderr.strip()}"
        )


def _prepare_profile() -> None:
    """Make the profile directory private and enforce the preferences before Chrome opens it."""
    PROFILE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    PROFILE_DIR.chmod(0o700)
    _enforce_prefs()


def _enforce_prefs() -> None:
    """Merge ``_ENFORCED_PREFS`` into the profile, leaving every other setting alone."""
    path = PROFILE_DIR / "Default" / "Preferences"
    try:
        prefs = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError as error:
        raise RuntimeError(f"{path} is corrupt; move it aside and run again") from error
    if not _merge(prefs, _ENFORCED_PREFS):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(path.name + ".tmp")
    staging.write_text(json.dumps(prefs), encoding="utf-8")
    staging.chmod(0o600)
    staging.replace(path)


def _merge(target: dict, changes: dict) -> bool:
    """Fold ``changes`` into ``target``; return whether anything was altered."""
    changed = False
    for key, value in changes.items():
        if isinstance(value, dict):
            box = target.get(key)
            if not isinstance(box, dict):
                box = target[key] = {}
                changed = True
            changed |= _merge(box, value)
        elif target.get(key) != value:
            target[key] = value
            changed = True
    return changed


def main() -> None:
    parser = argparse.ArgumentParser(description="Sign in once by hand and keep the session on disk.")
    parser.add_argument("--login", metavar="URL", help="open URL and wait for a manual sign-in")
    args = parser.parse_args()
    if not args.login:
        parser.error("nothing to do: pass --login URL")
    try:
        login(args.login)
    except RuntimeError as error:
        sys.exit(f"error: {error}")


if __name__ == "__main__":
    main()
