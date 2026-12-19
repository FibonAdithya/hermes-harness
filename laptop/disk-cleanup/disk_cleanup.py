#!/usr/bin/env python3
"""Daily laptop disk cleanup: tier 1 deletes caches, tier 2 reports and files a todo."""
from __future__ import annotations

import argparse
import dataclasses
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass
class Config:
    home: Path
    uid: int
    user: str
    tmp: Path
    docker: str
    uv: str
    hermes_wiki: str
    state_dir: Path
    threshold: int = 30 * 1024**3
    stale_days: int = 7
    dry_run: bool = False

    @classmethod
    def from_env(cls, dry_run: bool) -> "Config":
        home = Path.home()
        return cls(
            home=home,
            uid=os.getuid(),
            user=os.environ.get("USER") or Path(home).name,
            tmp=Path("/tmp"),
            docker=shutil.which("docker") or "/usr/bin/docker",
            uv=str(home / ".local/bin/uv"),
            hermes_wiki=str(home / ".local/bin/hermes-wiki"),
            state_dir=home / ".local/state/disk-cleanup",
            dry_run=dry_run,
        )


@dataclass
class StepResult:
    name: str
    status: str  # "ok", "skipped" or "failed"
    freed: int
    note: str = ""


class Skip(Exception):
    """A step raises this to report `skipped`, with its message as the note."""


def free_bytes_root() -> int:
    st = os.statvfs("/")
    return st.f_bavail * st.f_frsize


def gib(n: int) -> str:
    return f"{n / 1024**3:.1f}G"


def log_line(r: StepResult) -> str:
    return f"step={r.name} status={r.status} freed={gib(r.freed)} note={r.note}"


def run_step(
    name: str, fn: Callable[[], str], free_bytes: Callable[[], int]
) -> StepResult:
    before = free_bytes()
    try:
        note = fn()
        status = "ok"
    except Skip as e:
        note, status = str(e), "skipped"
    except Exception as e:  # noqa: BLE001 - a failing step must not stop the others
        note, status = repr(e), "failed"
    after = free_bytes()
    return StepResult(name, status, max(0, after - before), note or "")


# Filled in by Tasks 2 and 3.
TIER1: list[tuple[str, Callable[[Config, Runner, float], str]]] = []


def report_and_todo(cfg: Config, run: Runner, free: int) -> str:
    return "not built"


def main(
    argv: list[str],
    *,
    cfg: Config | None = None,
    run: Runner = subprocess.run,
    free_bytes: Callable[[], int] = free_bytes_root,
    now: Callable[[], float] = time.time,
) -> int:
    ap = argparse.ArgumentParser(description="Daily laptop disk cleanup")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if cfg is None:
        cfg = Config.from_env(args.dry_run)
    elif args.dry_run:
        cfg = dataclasses.replace(cfg, dry_run=True)

    free_before = free_bytes()
    failed = False
    for name, step in TIER1:
        r = run_step(name, lambda step=step: step(cfg, run, now()), free_bytes)
        print(log_line(r))
        failed |= r.status == "failed"
    free_after = free_bytes()
    print(f"free_before={gib(free_before)} free_after={gib(free_after)}")
    if free_after < cfg.threshold:
        r = run_step(
            "report", lambda: report_and_todo(cfg, run, free_after), free_bytes
        )
        print(log_line(r))
        failed |= r.status == "failed"
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
