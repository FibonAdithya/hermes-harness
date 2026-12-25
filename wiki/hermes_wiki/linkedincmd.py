"""`hermes-wiki linkedin ingest`: load LinkedIn exports from the downloads folder into the wiki.

Each run reads new AggregateAnalytics_*.xlsx files, appends one snapshot per export, regenerates
linkedin/performance.md and commits both at once. The downloads folder is only ever read.
"""
import hashlib
import json
import os
import random
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from .config import WikiConfig
from .linkedin_export import ExportError, parse_export
from .linkedin_page import render_page
from .todos import ATTEMPTS, Conflict, StoreError, TodoError, WriteUncertain

PATTERN = "AggregateAnalytics_*.xlsx"
PAGE, NOTES = "linkedin/performance.md", "linkedin/post-notes.md"
FIRST_YEAR = 2026
MIN_AGE = 60  # seconds; a younger file may still be downloading
TODO_TITLE = "LinkedIn export was not loaded: its format is not what we expect"


def _snapshots_path(year: int) -> str:
    return f"linkedin/snapshots-{year}.jsonl"


def _load_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {"ingested": list(data["ingested"]), "rejected": dict(data["rejected"])}
    except (OSError, ValueError, KeyError, TypeError):
        return {"ingested": [], "rejected": {}}


def _save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _candidates(downloads: Path, now: datetime, state: dict) -> dict[str, Path]:
    """Hash to path of the settled files that no earlier run handled."""
    found: dict[str, Path] = {}
    for path in sorted(downloads.glob(PATTERN)):
        try:
            if not path.is_file() or now.timestamp() - path.stat().st_mtime < MIN_AGE:
                continue
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            continue  # moved or deleted meanwhile; the next run looks again
        if sha not in state["ingested"] and sha not in state["rejected"]:
            found.setdefault(sha, path)
    return found


def _load_snapshots(path: str, text: str | None) -> list[dict]:
    out = []
    for n, line in enumerate((text or "").split("\n"), 1):
        if not line.strip():
            continue
        try:
            snapshot = json.loads(line)
        except ValueError:
            snapshot = None
        if not isinstance(snapshot, dict) or "sha256" not in snapshot:
            raise StoreError(f"{path} line {n} is not a snapshot; repair the file by hand")
        out.append(snapshot)
    return out


def _end_year(snapshot: dict) -> int:
    return int(snapshot["end"][:4])


def _changes(parsed: list[dict], files: dict[str, str | None], paths: list[str],
             now: datetime) -> tuple[int, dict[str, str]]:
    """How many exports are new to the wiki, and the files that change; no files when none is new."""
    known = [s for p in paths for s in _load_snapshots(p, files[p])]
    hashes = {s["sha256"] for s in known}
    new = [s for s in parsed if s["sha256"] not in hashes]
    if not new:
        return 0, {}
    changed: dict[str, str] = {}
    for snapshot in new:
        path = _snapshots_path(_end_year(snapshot))
        text = changed.get(path, files[path] or "")
        if text and not text.endswith("\n"):
            text += "\n"
        changed[path] = text + json.dumps(snapshot, sort_keys=True, ensure_ascii=False) + "\n"
    changed[PAGE] = render_page(known + new, files[NOTES] or "", now.date())
    return len(new), changed


def _store(tree, parsed: list[dict], *, now: datetime, dry_run: bool, out, err,
           sleep: Callable[[float], None]) -> None:
    """Commit the snapshots and the page on top of the wiki's current files."""
    years = [_end_year(s) for s in parsed]
    paths = [_snapshots_path(y) for y in range(min(FIRST_YEAR, *years), max(now.year, *years) + 1)]
    for attempt in range(ATTEMPTS):
        base, files = tree.head((*paths, PAGE, NOTES))
        count, changed = _changes(parsed, files, paths, now)
        if dry_run:
            print(changed[PAGE] if changed else "no new exports", file=out if changed else err)
            return
        if not changed:
            return
        try:
            tree.commit(base, changed, f"linkedin: ingest {count} export(s)")
            print(f"ingested {count} export(s)", file=out)
            return
        except Conflict:
            if attempt == ATTEMPTS - 1:
                raise StoreError(f"the wiki kept changing; gave up after {ATTEMPTS} attempts") from None
            sleep(0.5 * 2 ** attempt + random.uniform(0, 0.5))


def run_ingest(cfg: WikiConfig, *, tree, downloads: Path, now: datetime, dry_run: bool, retry_rejected: bool,
               add_todo: Callable[[str, list[str]], str], out, err, sleep: Callable[[float], None]) -> int:
    def fail(message: str) -> None:
        print(f"hermes-wiki: {message}", file=err)

    if cfg.public_only:
        fail("linkedin ingest is not available on a public_only wiki")
        return 2
    state_path = cfg.state_dir / "linkedin-state.json"
    state = _load_state(state_path)
    if retry_rejected and state["rejected"]:
        state["rejected"] = {}
        if not dry_run:
            _save_state(state_path, state)

    parsed, code = [], 0
    for sha, path in _candidates(downloads, now, state).items():
        try:
            parsed.append(parse_export(path, sha))
        except ImportError:
            fail("openpyxl is not installed; rerun wiki/install-laptop.sh")
            return 2
        except ExportError as e:
            fail(f"{path.name}: {e}")
            if dry_run:
                continue
            details = [f"File in {downloads}:", path.name, f"Reason: {e}",
                       "After fixing wiki/hermes_wiki/linkedin_export.py in hermes-harness, run: "
                       "hermes-wiki linkedin ingest --retry-rejected"]
            try:
                add_todo(TODO_TITLE, details)
            except TodoError as te:
                fail(f"cannot add a todo item, will try again next run: {te}")
                code = 1
                continue
            state["rejected"][sha] = str(e)
            _save_state(state_path, state)

    if not parsed:
        if dry_run:
            print("no new exports", file=err)
        return code
    try:
        _store(tree, parsed, now=now, dry_run=dry_run, out=out, err=err, sleep=sleep)
    except WriteUncertain:
        fail("timed out writing the wiki; the next run checks whether it landed")
        return 1
    except StoreError as e:
        fail(str(e))
        return 1
    if not dry_run:
        state["ingested"] += [s["sha256"] for s in parsed]
        _save_state(state_path, state)
    return code
