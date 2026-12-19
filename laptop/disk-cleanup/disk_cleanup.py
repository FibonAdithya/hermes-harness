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


def newest_mtime(path: Path) -> float:
    """Largest lstat mtime of `path` and everything below it; symlinks are never followed."""
    newest = path.lstat().st_mtime
    if path.is_symlink():
        return newest  # os.walk would list the target's entries
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        for name in dirnames + filenames:
            try:
                newest = max(newest, os.lstat(os.path.join(dirpath, name)).st_mtime)
            except OSError:
                continue  # vanished or unreadable during the walk
    return newest


def stale_entries(root: Path, now: float, days: int) -> list[Path]:
    cutoff = now - days * 86400
    stale = []
    for child in sorted(root.iterdir(), key=lambda p: p.name):
        try:
            if newest_mtime(child) < cutoff:
                stale.append(child)
        except OSError:
            continue
    return stale


def remove_entry(p: Path) -> None:
    if p.is_symlink() or not p.is_dir():
        p.unlink()
    else:
        shutil.rmtree(p)


def clean_stale(root: Path, now: float, days: int, dry_run: bool) -> str:
    if not root.is_dir():
        raise Skip(f"{root} does not exist")
    stale = stale_entries(root, now, days)
    if dry_run:
        return f"would remove {len(stale)}: " + ", ".join(p.name for p in stale)
    failed = []
    for p in stale:
        try:
            remove_entry(p)
        except OSError as e:
            failed.append(f"{p.name} ({e})")
    if failed:
        raise RuntimeError("could not remove: " + ", ".join(failed))
    return f"removed {len(stale)}"


TIER1: list[tuple[str, Callable[[Config, Runner, float], str]]] = [
    (
        "claude-scratch",
        lambda cfg, run, now: clean_stale(
            cfg.tmp / f"claude-{cfg.uid}" / "s", now, cfg.stale_days, cfg.dry_run
        ),
    ),
    (
        "pytest-tmp",
        lambda cfg, run, now: clean_stale(
            cfg.tmp / f"pytest-of-{cfg.user}", now, cfg.stale_days, cfg.dry_run
        ),
    ),
]

def docker_up(cfg: Config, run: Runner) -> bool:
    try:
        r = run([cfg.docker, "info"], capture_output=True, text=True, timeout=20)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def docker_step(cfg: Config, run: Runner, args: list[str]) -> str:
    if not docker_up(cfg, run):
        raise Skip("docker not running")
    if cfg.dry_run:
        return "would run: docker " + " ".join(args)
    r = run([cfg.docker, *args], capture_output=True, text=True, timeout=1800)
    if r.returncode != 0:
        raise RuntimeError(r.stderr)
    lines = r.stdout.strip().splitlines()
    return lines[-1] if lines else ""


def uv_prune(cfg: Config, run: Runner) -> str:
    if cfg.dry_run:
        return "would run: uv cache prune"
    env = {**os.environ, "UV_LOCK_TIMEOUT": "10"}
    r = run(
        [cfg.uv, "cache", "prune"],
        capture_output=True, text=True, timeout=1800, env=env,
    )
    if r.returncode != 0:
        if "lock" in r.stderr.lower():
            raise Skip("uv cache locked by a running uv process")
        raise RuntimeError(r.stderr)
    lines = r.stdout.strip().splitlines()
    return lines[-1] if lines else ""


def _docker_entry(name: str, args: list[str]):
    return (name, lambda cfg, run, now: docker_step(cfg, run, args))


TIER1.extend(
    [
        _docker_entry("docker-build-cache", ["builder", "prune", "-f", "--filter", "until=72h"]),
        _docker_entry("docker-dangling-images", ["image", "prune", "-f"]),
        _docker_entry("docker-stopped-containers", ["container", "prune", "-f", "--filter", "until=336h"]),
        ("uv-cache", lambda cfg, run, now: uv_prune(cfg, run)),
    ]
)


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
