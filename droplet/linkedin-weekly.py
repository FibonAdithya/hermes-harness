#!/usr/bin/env python3
"""Hermes cron --script for the weekly LinkedIn summary.

Runs under Hermes's venv Python, which does not have the `hermes_wiki` package, so this file is
stdlib-only. It prints a status, today's date, the posts to report and linkedin/performance.md,
which it reads inside `hermes-sandbox:latest` because the wiki files are root-owned.
Installed as a copy in ~/.hermes/scripts by droplet/install-linkedin.sh.
"""
import re
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

SBX_WIKI = Path.home() / ".hermes" / "sandboxes" / "docker" / "default" / "home" / "hermes-wiki"
IMAGE = "hermes-sandbox:latest"
MAX_AGE_DAYS = 7
REPORT_DAYS = 21  # long enough to show a post while it grows and once it has settled
_MISSING = 44
_COMMAND = f"[ -f /wiki/linkedin/performance.md ] || exit {_MISSING}; cat /wiki/linkedin/performance.md"
_LATEST = re.compile(r"^Latest export: \d{4}-\d{2}-\d{2} to (\d{4}-\d{2}-\d{2})\.", re.M)

_POST_ROW = re.compile(r"^\| (\d{4}-\d{2}-\d{2})[ |].*$", re.M)


class NoPage(Exception):
    pass


class WeeklyError(Exception):
    pass


def read_page(sbx_wiki: Path, run=subprocess.run) -> str:
    argv = ["docker", "run", "--rm", "--network=none", "-v", f"{sbx_wiki}:/wiki:ro", IMAGE, "sh", "-c", _COMMAND]
    try:
        proc = run(argv, capture_output=True, text=True, timeout=60)
    except (subprocess.TimeoutExpired, OSError) as e:
        raise WeeklyError(f"the container did not run: {e}") from None
    if proc.returncode == _MISSING:
        raise NoPage()
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip().splitlines()
        raise WeeklyError(f"reading the page exited {proc.returncode}: {detail[-1] if detail else ''}")
    return proc.stdout


def export_end(page: str) -> date:
    m = _LATEST.search(page)
    try:
        return date.fromisoformat(m.group(1))
    except (AttributeError, ValueError):
        raise WeeklyError("linkedin/performance.md has no readable `Latest export:` line") from None


def posts_to_report(page: str, today: date) -> list[str]:
    """Table rows of the posts published in the last REPORT_DAYS days, unchanged."""
    first = (today - timedelta(days=REPORT_DAYS)).isoformat()
    return [m.group(0) for m in _POST_ROW.finditer(page) if m.group(1) >= first]


def main(sbx_wiki: Path = SBX_WIKI, run=subprocess.run, today: date | None = None) -> int:
    today = today or date.today()
    try:
        page = read_page(sbx_wiki, run=run)
        needed = (today - export_end(page)).days > MAX_AGE_DAYS
    except NoPage:
        page, needed = "", True
    except WeeklyError as e:
        print(f"FATAL: {e}", file=sys.stderr)
        return 1
    print(f"STATUS: {'EXPORT_NEEDED' if needed else 'READY'}\nTODAY: {today}")
    if not needed:
        print("\n## Posts to report\n\n" + ("\n".join(posts_to_report(page, today)) or "None."))
    if page:
        sys.stdout.write("\n" + page)
    return 0


if __name__ == "__main__":
    sys.exit(main())
