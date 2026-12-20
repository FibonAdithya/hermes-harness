#!/usr/bin/env python3
"""Daily laptop disk cleanup: tier 1 deletes caches, tier 2 reports and files a todo."""
from __future__ import annotations

import argparse
import dataclasses
import datetime
import json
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


def _err(r: subprocess.CompletedProcess) -> str:
    return (r.stderr or "").strip() or f"exit {r.returncode}"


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


def _dev(path) -> int:
    return os.lstat(path).st_dev


def newest_mtime(path: Path) -> float:
    """Largest lstat mtime of `path` and everything below it; symlinks are never followed.

    Returns inf if a directory below `path` is on another device, so the entry is never stale.
    """
    newest = path.lstat().st_mtime
    if path.is_symlink():
        return newest  # os.walk would list the target's entries
    dev = _dev(path)
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        for d in dirnames:
            try:
                if _dev(os.path.join(dirpath, d)) != dev:
                    return float("inf")
            except OSError:
                continue
        for name in dirnames + filenames:
            try:
                newest = max(newest, os.lstat(os.path.join(dirpath, name)).st_mtime)
            except OSError:
                continue  # vanished or unreadable during the walk
    return newest


def stale_entries(root: Path, now: float, days: int) -> list[Path]:
    cutoff = now - days * 86400
    root_dev = _dev(root)
    stale = []
    for child in sorted(root.iterdir(), key=lambda p: p.name):
        try:
            if _dev(child) != root_dev:
                continue  # a mount point: never delete another filesystem's contents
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
        except FileNotFoundError:
            continue  # vanished meanwhile: the goal is met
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
        raise RuntimeError(_err(r))
    lines = r.stdout.strip().splitlines()
    return lines[-1] if lines else ""


def parse_finished(s: str) -> datetime.datetime | None:
    """Parse Docker's State.FinishedAt; None if unparseable or Docker's zero time."""
    s = s.strip()
    if "." in s:
        head, _, tail = s.partition(".")
        i = 0
        while i < len(tail) and tail[i].isdigit():
            i += 1
        s = head + tail[i:]
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    if d.year == 1:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d


def docker_old_containers(cfg: Config, run: Runner, now: float) -> str:
    if not docker_up(cfg, run):
        raise Skip("docker not running")
    r = run(
        [cfg.docker, "ps", "-a", "--filter", "status=exited", "--format", "{{.ID}}"],
        capture_output=True, text=True, timeout=60,
    )
    if r.returncode != 0:
        raise RuntimeError(_err(r))
    ids = r.stdout.split()
    if not ids:
        return "removed 0"
    r = run(
        [cfg.docker, "inspect", "--format", "{{.Id}} {{.State.FinishedAt}}", *ids],
        capture_output=True, text=True, timeout=60,
    )
    if r.returncode != 0:
        raise RuntimeError(_err(r))
    cutoff = now - 14 * 86400
    old = []
    for line in r.stdout.splitlines():
        cid, _, finished = line.strip().partition(" ")
        d = parse_finished(finished)
        if cid and d is not None and d.timestamp() < cutoff:
            old.append(cid)
    if not old:
        return "removed 0"
    if cfg.dry_run:
        return f"would remove {len(old)}: " + ", ".join(c[:12] for c in old)
    r = run([cfg.docker, "rm", *old], capture_output=True, text=True, timeout=1800)
    if r.returncode != 0:
        raise RuntimeError(_err(r))
    return f"removed {len(old)}"


def uv_prune(cfg: Config, run: Runner) -> str:
    if cfg.dry_run:
        return "would run: uv cache prune"
    env = {**os.environ, "UV_LOCK_TIMEOUT": "10"}
    r = run(
        [cfg.uv, "cache", "prune"],
        capture_output=True, text=True, timeout=1800, env=env,
    )
    if r.returncode != 0:
        if "waiting for lock" in r.stderr.lower():
            raise Skip("uv cache locked by a running uv process")
        raise RuntimeError(_err(r))
    lines = r.stdout.strip().splitlines()
    return lines[-1] if lines else ""


def _docker_entry(name: str, args: list[str]):
    return (name, lambda cfg, run, now: docker_step(cfg, run, args))


TIER1.extend(
    [
        _docker_entry("docker-build-cache", ["builder", "prune", "-f", "--filter", "until=72h"]),
        _docker_entry("docker-dangling-images", ["image", "prune", "-f"]),
        ("docker-stopped-containers", lambda cfg, run, now: docker_old_containers(cfg, run, now)),
        ("uv-cache", lambda cfg, run, now: uv_prune(cfg, run)),
    ]
)


@dataclass
class Item:
    label: str
    size: int
    hint: str


_UNITS = {"B": 1, "kB": 10**3, "MB": 10**6, "GB": 10**9, "TB": 10**12}


def parse_docker_size(s: str) -> int:
    """Docker prints decimal units: B, kB, MB, GB, TB. Anything else (e.g. N/A) is 0."""
    s = s.strip()
    for unit in sorted(_UNITS, key=len, reverse=True):
        if s.endswith(unit):
            try:
                return int(float(s[: -len(unit)]) * _UNITS[unit])
            except ValueError:
                return 0
    return 0


def docker_items(cfg: Config, run: Runner) -> list[Item]:
    if not docker_up(cfg, run):
        return []
    r = run(
        [cfg.docker, "system", "df", "-v", "--format", "{{json .}}"],
        capture_output=True, text=True, timeout=120,
    )
    if r.returncode != 0:
        raise RuntimeError(_err(r))
    data = json.loads(r.stdout)
    items = []
    for img in data.get("Images") or []:
        if img.get("Tag") == "<none>":
            continue
        label = f"{img['Repository']}:{img['Tag']}"
        n = img.get("Containers", "0")
        items.append(
            Item(label, parse_docker_size(img.get("Size", "")),
                 f"docker rmi {label} (used by {n} container{'' if n == '1' else 's'})")
        )
    for vol in data.get("Volumes") or []:
        if vol.get("Links") != "0":
            continue
        items.append(
            Item(f"volume {vol['Name']}", parse_docker_size(vol.get("Size", "")),
                 f"docker volume rm {vol['Name']}")
        )
    return items


def dir_size(p: Path) -> int:
    total = 0
    for dirpath, dirnames, filenames in os.walk(p, followlinks=False):
        for name in dirnames + filenames:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_blocks * 512
            except OSError:
                continue
    return total


def _walk_same_device(root: Path, skip: set[str]):
    """os.walk below `root` that prunes `skip` names and other filesystems; the caller may prune more."""
    try:
        dev = root.stat().st_dev
    except OSError:
        return
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        keep = []
        for d in dirnames:
            if d in skip:
                continue
            try:
                if os.lstat(os.path.join(dirpath, d)).st_dev != dev:
                    continue
            except OSError:
                continue
            keep.append(d)
        dirnames[:] = keep
        yield dirpath, dirnames, filenames


def cargo_targets(home: Path) -> list[Item]:
    items = []
    for dirpath, dirnames, _ in _walk_same_device(home, {".git", "node_modules"}):
        if "target" in dirnames and (Path(dirpath) / "target" / "CACHEDIR.TAG").is_file():
            t = Path(dirpath) / "target"
            items.append(Item(str(t), dir_size(t), f"cargo clean in {dirpath}"))
            dirnames.remove("target")
    return items


def data_dirs(root: Path, min_size: int = 1024**3) -> list[Item]:
    items = []
    for dirpath, dirnames, _ in _walk_same_device(root, {".git", ".venv", "node_modules"}):
        for d in [d for d in dirnames if d in ("runs", "data")]:
            dirnames.remove(d)
            path = Path(dirpath) / d
            size = dir_size(path)
            if size >= min_size:
                items.append(Item(str(path), size, "check before deleting: may hold results"))
    return items


def todo_text(
    free: int,
    items: list[Item],
    today: str,
    errors: list[str] | None = None,
    *,
    threshold: int = 30 * 1024**3,
) -> tuple[str, list[str]]:
    title = f"Laptop disk: {gib(free)} free on /, below {gib(threshold)}. Decide what to delete"
    details = [
        f"From disk-cleanup.timer on {today}. It already removed caches; "
        "these are the largest things it may not delete."
    ]
    for it in sorted(items, key=lambda i: i.size, reverse=True)[:10]:
        details.append(f"{gib(it.size)}  {it.label}: {it.hint}")
    details.extend(errors or [])
    details.append("Logs: journalctl --user -u disk-cleanup.service")
    return title[:120], [d[:300] for d in details]


def _wiki(cfg: Config, run: Runner, *args: str) -> subprocess.CompletedProcess:
    return run([cfg.hermes_wiki, "todo", *args], capture_output=True, text=True, timeout=120)


def upsert_todo(cfg: Config, run: Runner, title: str, details: list[str]) -> str:
    state = cfg.state_dir / "todo-id"
    if state.exists():
        todo_id = state.read_text().strip()
        if todo_id:
            r = _wiki(cfg, run, "show", "--json", todo_id)
            alive = False
            if r.returncode != 0 and "no item with id" not in (r.stderr or ""):
                raise RuntimeError(f"hermes-wiki todo show failed: {_err(r)}")
            if r.returncode == 0:
                try:
                    alive = json.loads(r.stdout).get("status") in ("open", "suggested")
                except (ValueError, AttributeError):
                    alive = False
            if alive:
                args = ["edit", todo_id, "--title", title, "--clear-details"]
                for d in details:
                    args += ["--add-detail", d]
                e = _wiki(cfg, run, *args)
                if e.returncode != 0:
                    raise RuntimeError(_err(e))
                return f"updated {todo_id}"
    args = ["add", title, "--project", "hermes-harness"]
    for d in details:
        args += ["--detail", d]
    a = _wiki(cfg, run, *args)
    if a.returncode != 0:
        raise RuntimeError(_err(a))
    lines = [ln.strip() for ln in a.stdout.splitlines() if ln.strip()]
    if not lines:
        raise RuntimeError("hermes-wiki todo add printed no id")
    try:
        cfg.state_dir.mkdir(parents=True, exist_ok=True)
        state.write_text(lines[-1] + "\n")
    except OSError as e:
        raise RuntimeError(f"added todo {lines[-1]} but could not save its id: {e}") from e
    return f"added {lines[-1]}"


def report_and_todo(cfg: Config, run: Runner, free: int) -> str:
    items: list[Item] = []
    errors: list[str] = []
    failed: list[str] = []
    sources = [
        ("docker", lambda: docker_items(cfg, run)),
        ("cargo", lambda: cargo_targets(cfg.home)),
        ("data", lambda: data_dirs(cfg.home / "TIG")),
    ]
    for name, fn in sources:
        try:
            items += fn()
        except Exception as e:  # noqa: BLE001 - one failing source must not hide the others
            failed.append(name)
            errors.append(f"{name} listing failed: {e!r}"[:200])
    title, details = todo_text(
        free, items, time.strftime("%Y-%m-%d"), errors, threshold=cfg.threshold
    )
    if cfg.dry_run:
        print(title)
        for d in details:
            print(d)
        return "would add or update todo"
    note = upsert_todo(cfg, run, title, details)
    return note + (f" (failed sources: {', '.join(failed)})" if failed else "")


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
    ap.add_argument("--threshold-gib", type=int, help="report when free space is below this many GiB")
    args = ap.parse_args(argv)
    if cfg is None:
        cfg = Config.from_env(args.dry_run)
    elif args.dry_run:
        cfg = dataclasses.replace(cfg, dry_run=True)
    if args.threshold_gib is not None:
        cfg = dataclasses.replace(cfg, threshold=args.threshold_gib * 1024**3)

    free_before = free_bytes()
    failed = False
    for name, step in TIER1:
        r = run_step(name, lambda step=step: step(cfg, run, now()), free_bytes)
        print(log_line(r), flush=True)
        failed |= r.status == "failed"
    free_after = free_bytes()
    print(f"free_before={gib(free_before)} free_after={gib(free_after)}", flush=True)
    if free_after < cfg.threshold:
        r = run_step(
            "report", lambda: report_and_todo(cfg, run, free_after), free_bytes
        )
        print(log_line(r), flush=True)
        failed |= r.status == "failed"
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
