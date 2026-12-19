# Laptop Disk Cleanup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A daily systemd user timer on the laptop that deletes data which regenerates at no cost,
and keeps one todo item up to date when free space on `/` stays below 30G.

**Architecture:** One stdlib-only Python script, `laptop/disk-cleanup/disk_cleanup.py`. Every
external command goes through an injected `run` callable and free space through an injected
`free_bytes` callable, so tests check the exact commands without Docker, uv or the wiki. Folder
deletion is tested on real temporary directories. An install script copies the script and two
unit files into the user's home.

**Tech Stack:** Python 3.10 standard library (`/usr/bin/python3` on the laptop is 3.10.12), pytest,
systemd user units.

**Spec:** `docs/ai/specs/2026-12-19-laptop-disk-cleanup-design.md`

## Global Constraints

- No sudo, no third-party Python packages. Code must run on Python 3.10.
- Tier 1 only deletes; tier 2 never deletes. No step uses `--force` on uv.
- Threshold: free space on `/` below `30 * 1024**3` bytes (30G as `df -h` prints it).
- Stale rule: newest mtime of anything inside the entry is more than 7 days old.
- Docker filters: build cache `until=72h`, containers `until=336h`.
- uv: `UV_LOCK_TIMEOUT=10`; lock held means `skipped`, not `failed`.
- Todo: title at most 120 characters, at most 15 detail lines, each at most 300 characters.
- Commands are called by absolute path: `docker` from `shutil.which("docker")` falling back to
  `/usr/bin/docker`, `uv` at `~/.local/bin/uv`, `hermes-wiki` at `~/.local/bin/hermes-wiki`.
- Every `run` call passes a timeout (prune commands 1800 s, `docker info` 20 s, wiki calls 120 s)
  and `capture_output=True, text=True`, because the steps read `stdout` and `stderr` as strings.
- Tests never run a real command and never touch a real path: every `main()` test passes a `cfg`
  rooted in `tmp_path`, a `FakeRun`, and a monkeypatched `TIER1`.

## Review Focus

1. **A scratch folder whose top level is old but a deep file is new** must be kept. This is the
   live-session case and the reason for the newest-mtime rule. Test in Task 2.
2. **A symlink inside a scratch or pytest folder pointing outside it** (for example at a repo)
   must be unlinked, never followed. `rmtree` on a link raises, and walking into it would delete
   the target. Test in Task 2.
3. **Docker installed but the daemon is down** must give `skipped` on all three Docker steps,
   not three failures and a red unit every day. Test in Task 3.
4. **The saved todo id points to an item the owner closed or removed** must lead to a new item,
   not an edit of a closed one or a crash. Test in Task 4.
5. **`/tmp/claude-$UID/s` or `/tmp/pytest-of-$USER` does not exist** (for example after a reboot)
   must give `skipped`. Test in Task 2.

---

## File Structure

| File | Responsibility |
|---|---|
| `laptop/disk-cleanup/disk_cleanup.py` | the job: config, step runner, tier 1 steps, tier 2 report, todo, `main` |
| `laptop/disk-cleanup/tests/test_runner.py` | step runner, exit code, log lines |
| `laptop/disk-cleanup/tests/test_folders.py` | stale-folder rule and deletion |
| `laptop/disk-cleanup/tests/test_tools.py` | Docker and uv steps |
| `laptop/disk-cleanup/tests/test_report.py` | tier 2 listing and todo upsert |
| `laptop/disk-cleanup/tests/conftest.py` | `FakeRun`: records argv, returns scripted results |
| `laptop/disk-cleanup/units/disk-cleanup.service`, `.timer` | systemd user units |
| `laptop/disk-cleanup/install.sh` | copies script and units, reloads systemd |
| `laptop/disk-cleanup/README.md` | install, dry run, logs, uninstall |
| `.github/workflows/ci.yml` | new `laptop` job |

---

### Task 1: Config, step runner and `main`

**Files:**
- Create: `laptop/disk-cleanup/disk_cleanup.py`, `laptop/disk-cleanup/tests/conftest.py`,
  `laptop/disk-cleanup/tests/test_runner.py`

**Interfaces:**
- Produces:
  - `@dataclass Config(home: Path, uid: int, user: str, tmp: Path, docker: str, uv: str,
    hermes_wiki: str, state_dir: Path, threshold: int = 30 * 1024**3, stale_days: int = 7,
    dry_run: bool = False)`; `Config.from_env(dry_run: bool) -> Config` (`state_dir` is
    `~/.local/state/disk-cleanup`, `tmp` is `/tmp`).
  - `@dataclass StepResult(name: str, status: str, freed: int, note: str = "")`, with status one
    of `"ok"`, `"skipped"`, `"failed"`.
  - `class Skip(Exception)`: a step raises it to report `skipped` with its message as the note.
  - `Runner = Callable[..., subprocess.CompletedProcess]` with the signature of `subprocess.run`.
  - `run_step(name: str, fn: Callable[[], str], free_bytes: Callable[[], int]) -> StepResult`:
    measures free space before and after `fn`; `freed = max(0, after - before)`; `fn`'s return
    value is the note; `Skip` → `skipped`; any other exception → `failed` with `repr` as note.
  - `gib(n: int) -> str`: `"12.3G"`, bytes / 1024**3 with one decimal.
  - `log_line(r: StepResult) -> str`: `"step=<name> status=<status> freed=<gib> note=<note>"`.
  - `main(argv: list[str], *, cfg: Config | None = None, run: Runner = subprocess.run,
    free_bytes: Callable[[], int] = free_bytes_root, now: Callable[[], float] = time.time) -> int`:
    parses `--dry-run`, runs every tier 1 step (Tasks 2 and 3) in order through `run_step`, prints
    one log line per step and a line `"free_before=<gib> free_after=<gib>"`. If free space after
    tier 1 is below `cfg.threshold`, it runs tier 2 as one more `run_step` named `"report"` that
    calls `report_and_todo(cfg, run, free)` and prints its log line. Returns 1 if any step,
    including `"report"`, failed, else 0.
  - `free_bytes_root() -> int`: `os.statvfs("/")`, `f_bavail * f_frsize`.
- `FakeRun` in conftest: `FakeRun(results: dict[str, CompletedProcess])` keyed on the argv joined
  with spaces, prefix match on the longest key; records `calls: list[tuple[list[str], dict]]`
  (argv and kwargs); unmatched argv returns exit 0 with empty output. It raises `AssertionError`
  if a call lacks `capture_output=True`, `text=True` or a `timeout`, so a step that forgets them
  fails every test that reaches it.
- `cfg` fixture in conftest: `Config` with `home=tmp_path/"home"`, `tmp=tmp_path/"tmp"`,
  `state_dir=tmp_path/"state"`, `docker="/x/docker"`, `uv="/x/uv"`, `hermes_wiki="/x/hermes-wiki"`,
  `uid=1000`, `user="u"`.

In this task `main` runs the step list it is given by a module-level
`TIER1: list[tuple[str, Callable[[Config, Runner, float], str]]]`, which starts empty and is filled
by Tasks 2 and 3. Tier 2 is a call to `report_and_todo(cfg: Config, run: Runner, free: int) -> str`,
a stub returning `"not built"` until Task 4.

- [ ] **Step 1: Write the failing tests** in `tests/test_runner.py`:
  - `test_run_step_measures_freed`: free values 100 then 350 → `StepResult("x", "ok", 250, note)`.
  - `test_run_step_never_negative`: 350 then 100 → `freed == 0`.
  - `test_run_step_skip`: `fn` raises `Skip("docker down")` → status `"skipped"`, note `"docker down"`.
  - `test_run_step_failure_does_not_raise`: `fn` raises `RuntimeError("boom")` → status `"failed"`,
    `"boom"` in note.
  - `test_main_exit_code`: monkeypatch `TIER1` with a failing step **first** and an ok step second;
    `main([], cfg=cfg, run=FakeRun({}), ...)` returns 1 and both steps' log lines are printed
    (`capsys`), so a runner that stops at the first failure fails the test; with only the ok step
    it returns 0.
  - `test_main_runs_tier2_only_below_threshold`: monkeypatch `TIER1` to `[]` and `report_and_todo`
    to record calls; pass `cfg` and `run=FakeRun({})`. `free_bytes` returning `threshold - 1` →
    called once; returning `threshold` → not called.
  - `test_log_line`: `log_line(StepResult("uv", "ok", 3 * 1024**3, "pruned"))` ==
    `"step=uv status=ok freed=3.0G note=pruned"`.
- [ ] **Step 2: Run** `cd laptop/disk-cleanup && uv run --with pytest python -m pytest -q tests/test_runner.py`.
  Expected: errors importing `disk_cleanup`.
- [ ] **Step 3: Implement** the Interfaces above in `disk_cleanup.py` with shebang
  `#!/usr/bin/env python3`. Tests import it with `sys.path` set in `conftest.py` to the folder.
- [ ] **Step 4: Run** the same command. Expected: 7 passed.
- [ ] **Step 5: Commit** `laptop/disk-cleanup/disk_cleanup.py` and the two test files:
  `feat(disk-cleanup): step runner, log lines and exit code`.

---

### Task 2: Stale folder steps (scratch and pytest)

**Files:**
- Modify: `laptop/disk-cleanup/disk_cleanup.py`
- Create: `laptop/disk-cleanup/tests/test_folders.py`

**Interfaces:**
- Consumes: `Config`, `Skip`, `TIER1` from Task 1.
- Produces:
  - `newest_mtime(path: Path) -> float`: the largest `lstat().st_mtime` of `path` and every entry
    below it. Uses `os.walk(followlinks=False)` and `lstat`, so a symlink counts by its own mtime
    and is never followed. Entries that vanish or can't be read during the walk are ignored.
  - `stale_entries(root: Path, now: float, days: int) -> list[Path]`: direct children of `root`
    whose `newest_mtime` is older than `now - days * 86400`, sorted by name.
  - `remove_entry(p: Path) -> None`: a symlink or file → `unlink`; a directory → `shutil.rmtree`.
  - `clean_stale(root: Path, now: float, days: int, dry_run: bool) -> str`: raises `Skip` when
    `root` does not exist. Returns `"removed N"` (or `"would remove N: a, b, ..."` in dry run,
    names only). If some removals fail, it removes the rest and raises `RuntimeError` naming them.
  - Two `TIER1` entries: `("claude-scratch", ...)` on `cfg.tmp / f"claude-{cfg.uid}" / "s"` and
    `("pytest-tmp", ...)` on `cfg.tmp / f"pytest-of-{cfg.user}"`, both with `cfg.stale_days`.

- [ ] **Step 1: Write the failing tests** in `tests/test_folders.py`, using `tmp_path` and
  `os.utime` to set times relative to a fixed `NOW = 1_800_000_000.0`:
  - `test_old_folder_is_stale`: folder and its file 8 days old → in `stale_entries`.
  - `test_deep_new_file_keeps_folder`: folder 30 days old, `a/b/c.txt` 1 day old → not stale.
  - `test_six_days_is_not_stale`: everything 6 days old → not stale.
  - `test_exactly_seven_days_is_not_stale`: newest mtime exactly `NOW - 7 * 86400` → not stale
    ("more than 7 days" is strict, so this catches `<=` in place of `<`).
  - `test_symlink_not_followed`: `tmp_path/root/old/link` is a symlink to `tmp_path/outside/f`,
    whose mtime is `NOW`. Create every entry first, then set times: the link's own time with
    `os.utime(link, (t, t), follow_symlinks=False)`, then `old`'s time, all 30 days old
    (creating the link touches both, so setting times earlier leaves the folder fresh). The
    folder is stale (the target's time is not read), and after `clean_stale` on `root`,
    `outside/f` still exists.
  - `test_missing_root_skips`: `clean_stale(tmp_path / "nope", ...)` raises `Skip`.
  - `test_dry_run_deletes_nothing`: one stale folder; dry run returns a note naming it, the folder
    still exists.
  - `test_clean_removes_only_stale`: one stale and one fresh folder → returns `"removed 1"`, only
    the fresh one remains.
- [ ] **Step 2: Run** `uv run --with pytest python -m pytest -q tests/test_folders.py`.
  Expected: failures on the missing names.
- [ ] **Step 3: Implement** the Interfaces above.
- [ ] **Step 4: Run** the full suite. Expected: 15 passed.
- [ ] **Step 5: Commit**: `feat(disk-cleanup): remove scratch and pytest folders untouched for 7 days`.

---

### Task 3: Docker and uv steps

**Files:**
- Modify: `laptop/disk-cleanup/disk_cleanup.py`
- Create: `laptop/disk-cleanup/tests/test_tools.py`

**Interfaces:**
- Consumes: `Config`, `Runner`, `Skip`, `TIER1` from Task 1.
- Produces:
  - `docker_up(cfg: Config, run: Runner) -> bool`: `[cfg.docker, "info"]`, `timeout=20`; false if
    the binary is missing (`FileNotFoundError`), the call times out, or the exit code is non-zero.
  - `docker_step(cfg: Config, run: Runner, args: list[str]) -> str`: raises `Skip("docker not running")`
    unless `docker_up`; in dry run returns `"would run: docker <args>"` without running it;
    otherwise runs `[cfg.docker, *args]` with `timeout=1800`, returns the last line of stdout
    (`"Total reclaimed space: ..."`), raises `RuntimeError(stderr)` on non-zero exit.
  - Three `TIER1` entries, in this order and with these exact args:
    `("docker-build-cache", ["builder", "prune", "-f", "--filter", "until=72h"])`,
    `("docker-dangling-images", ["image", "prune", "-f"])`,
    `("docker-stopped-containers", ["container", "prune", "-f", "--filter", "until=336h"])`.
  - `uv_prune(cfg: Config, run: Runner) -> str`: dry run returns `"would run: uv cache prune"`.
    Otherwise runs `[cfg.uv, "cache", "prune"]` with `env` = `os.environ` plus
    `UV_LOCK_TIMEOUT="10"`, `timeout=1800`. Non-zero exit with `"lock"` in stderr (case-insensitive)
    raises `Skip("uv cache locked by a running uv process")`; other non-zero raises `RuntimeError`.
    `TIER1` entry `("uv-cache", ...)` goes last.
  - Final `TIER1` order: claude-scratch, pytest-tmp, docker-build-cache, docker-dangling-images,
    docker-stopped-containers, uv-cache.

- [ ] **Step 1: Write the failing tests** in `tests/test_tools.py` with `FakeRun`:
  - `test_docker_prune_commands`: docker up; after running the three Docker steps, the recorded
    argv that contain `"prune"` are exactly these, in this order (`docker info` runs before each): `[docker, "builder", "prune", "-f", "--filter", "until=72h"]`,
    `[docker, "image", "prune", "-f"]`, `[docker, "container", "prune", "-f", "--filter", "until=336h"]`.
  - `test_docker_down_skips_all_three`: `docker info` exits 1 → each of the three raises `Skip`, and
    no `prune` argv was recorded.
  - `test_docker_missing_binary_skips`: `run` raises `FileNotFoundError` → `Skip`.
  - `test_docker_dry_run_runs_no_prune`: dry run → no argv containing `"prune"` recorded.
  - `test_uv_lock_is_skip`: exit 2 with stderr `"error: Timeout (10s) when waiting for lock on ..."`
    → `Skip`; and the recorded kwargs have `env["UV_LOCK_TIMEOUT"] == "10"`.
  - `test_uv_never_forces`: no recorded uv argv contains `"--force"` and the argv is exactly
    `[uv, "cache", "prune"]`.
  - `test_uv_other_error_fails`: exit 2 with stderr `"error: permission denied"` → `RuntimeError`.
  - `test_tier1_order`: `[name for name, _ in TIER1]` equals the order above.
- [ ] **Step 2: Run** `uv run --with pytest python -m pytest -q tests/test_tools.py`. Expected: failures.
- [ ] **Step 3: Implement** the Interfaces above.
- [ ] **Step 4: Run** the full suite. Expected: 23 passed.
- [ ] **Step 5: Check the uv lock message for real.** While a `uvx` MCP proxy is running
  (`pgrep -fa uvx` shows one; start any Claude session if not), run
  `UV_LOCK_TIMEOUT=10 ~/.local/bin/uv cache prune; echo "exit=$?"` and confirm stderr contains
  `lock`. If it does not, change the match in `uv_prune` and the test's stderr to the real text.
  If no lock is held the command will prune the cache, which is the intended tier 1 behaviour.
- [ ] **Step 6: Commit**: `feat(disk-cleanup): docker and uv prune steps`.

---

### Task 4: Tier 2 report and todo item

**Files:**
- Modify: `laptop/disk-cleanup/disk_cleanup.py`
- Create: `laptop/disk-cleanup/tests/test_report.py`

**Interfaces:**
- Consumes: `Config`, `Runner`, `gib`, `docker_up` from Tasks 1 and 3.
- Produces:
  - `@dataclass Item(label: str, size: int, hint: str)`; `hint` says how to delete it, for
    example `"docker rmi actian/vectorai:latest (used by 1 container)"` or `"cargo clean in <repo>"`.
  - `parse_docker_size(s: str) -> int`: decimal units as Docker prints them: `B`, `kB`, `MB`, `GB`,
    `TB` (`"2.66GB"` → `2_660_000_000`, `"0B"` → 0, `"N/A"` → 0).
  - `docker_items(cfg: Config, run: Runner) -> list[Item]`: `[]` unless `docker_up`. Runs
    `[cfg.docker, "system", "df", "-v", "--format", "{{json .}}"]`. Images with `Tag != "<none>"`
    (label `repo:tag`, size from `Size`, hint names container count from `Containers`), and volumes
    with `Links == "0"` (label `volume <Name>`, size from `Size`, hint `"docker volume rm <Name>"`).
  - `dir_size(p: Path) -> int`: sum of `lstat().st_blocks * 512` below `p`, no symlink following.
  - `cargo_targets(home: Path) -> list[Item]`: `os.walk(home)`; a directory named `target` that
    contains `CACHEDIR.TAG` is an item (hint `"cargo clean in <parent>"`) and is not descended
    into. Prunes `.git` and `node_modules` from the walk, and any directory on a different device
    from `home` (`st_dev`), so a network mount under `$HOME` is never walked. Hidden directories
    are walked, because chain and fleet worktrees live under `~/.local/state` and `~/.fleet`.
  - `data_dirs(root: Path, min_size: int = 1024**3) -> list[Item]`: directories named `runs` or
    `data` under `root` (`~/TIG`); each is never descended into, and is an item if it holds at
    least `min_size`; same device rule as `cargo_targets`; prunes `.git`, `.venv`,
    `node_modules`. Hint: `"check before deleting: may hold results"`.
  - `todo_text(free: int, items: list[Item], today: str) -> tuple[str, list[str]]`: title
    `f"Laptop disk: {gib(free)} free on /, below 30G. Decide what to delete"`; details: one line
    `"From disk-cleanup.timer on <today>. It already removed caches; these are the largest things it may not delete."`,
    then up to 10 lines `"<gib(size)>  <label>: <hint>"` for the largest items, then
    `"Logs: journalctl --user -u disk-cleanup.service"`. Every line cut to 300 characters.
  - `upsert_todo(cfg: Config, run: Runner, title: str, details: list[str]) -> str`: reads
    `cfg.state_dir / "todo-id"`. If it exists and `[hermes_wiki, "todo", "show", "--json", id]`
    exits 0 with `json["status"]` in `("open", "suggested")` (the real record has `status` one of
    `open`, `suggested`, `done`, and `closed` is a dict or null), runs
    `[hermes_wiki, "todo", "edit", id, "--title", title,
    "--clear-details", "--add-detail", d1, "--add-detail", d2, ...]` and returns `"updated <id>"`.
    Otherwise runs `[hermes_wiki, "todo", "add", title, "--project", "hermes-harness",
    "--detail", d1, ...]`, takes the id from the last non-empty stdout line, writes it to the state
    file (creating `state_dir`), returns `"added <id>"`. Non-zero exit on add or edit raises
    `RuntimeError`. All calls `timeout=120`.
  - `report_and_todo(cfg: Config, run: Runner, free: int) -> str` replaces the Task 1 stub: gathers
    the three lists, builds the text with `free` and today's date, and in dry run prints title
    and details and returns `"would add or update todo"` without calling the wiki.

- [ ] **Step 1: Write the failing tests** in `tests/test_report.py`:
  - `test_parse_docker_size`: `"2.66GB"` → `2_660_000_000`, `"26.68MB"` → `26_680_000`,
    `"119.6kB"` → `119_600`, `"0B"` → 0, `"N/A"` → 0.
  - `test_docker_items`: `FakeRun` returns a `system df` JSON with one tagged image, one
    `<none>` image, one volume with `Links "0"` and one with `Links "1"` → exactly two items, the
    tagged image and the unlinked volume.
  - `test_cargo_targets`: `tmp_path/a/target/CACHEDIR.TAG` plus `tmp_path/a/target/x/target/CACHEDIR.TAG`
    and `tmp_path/b/target/` without the tag → one item, for `a/target`.
  - `test_cargo_targets_in_hidden_dir`: `tmp_path/.fleet/w/target/CACHEDIR.TAG` → found.
  - `test_data_dirs_threshold`: `runs` holding 2 KiB and `data` holding 0 bytes, `min_size=1024`
    → only `runs`.
  - `test_todo_text_limits`: 25 items with distinct sizes and 400-character labels that each start
    with a unique short name → title ≤ 120 characters, at most 15 details, every detail ≤ 300
    characters, and the first item line (detail 2) contains the largest item's name.
  - `test_upsert_adds_when_no_state`: no state file; add prints `"0a1b2c\n"` → returns
    `"added 0a1b2c"`, state file holds `0a1b2c`, recorded argv starts
    `[hermes_wiki, "todo", "add", title, "--project", "hermes-harness"]`.
  - `test_upsert_edits_open_item`: state `0a1b2c`; show returns
    `{"id": "0a1b2c", "status": "open", "closed": null}` → one `edit` call with
    `--clear-details`, no `add` call.
  - `test_upsert_adds_when_closed`: show returns `{"id": "0a1b2c", "status": "done",
    "closed": {"at": "2026-12-20", "by": "owner", "reason": "done"}}` → `add` is called and
    the state file now holds the new id.
  - `test_upsert_adds_when_removed`: show exits 1 → `add` is called.
  - `test_report_dry_run_calls_no_wiki`: dry run → no recorded argv contains `"todo"`.
- [ ] **Step 2: Run** `uv run --with pytest python -m pytest -q tests/test_report.py`. Expected: failures.
- [ ] **Step 3: Implement** the Interfaces above.
- [ ] **Step 4: Run** the full suite. Expected: 34 passed.
- [ ] **Step 5: Commit**: `feat(disk-cleanup): tier 2 report kept in one todo item`.

---

### Task 5: Units, install script, CI and README

**Files:**
- Create: `laptop/disk-cleanup/units/disk-cleanup.service`, `laptop/disk-cleanup/units/disk-cleanup.timer`,
  `laptop/disk-cleanup/install.sh`, `laptop/disk-cleanup/README.md`
- Modify: `.github/workflows/ci.yml`, `docs/ai/specs/2026-12-19-laptop-disk-cleanup-design.md`
  ("Where it lives": units and script are copied, not symlinked; see below)

The spec said to symlink the units into the repo, as `chaind.service` is. The main checkout
`~/hermes-harness` sits on a feature branch with uncommitted work, and this worktree is deleted
after merge, so a symlink would point at a path that changes or disappears. We copy instead, as
`wiki/install-laptop.sh` does, and record that in the spec.

- [ ] **Step 1: Write the units.** Service: `Type=oneshot`,
  `ExecStart=/usr/bin/python3 %h/.local/lib/disk-cleanup/disk_cleanup.py`,
  `Environment=SSH_AUTH_SOCK=%t/keyring/ssh`, `Nice=19`, `IOSchedulingClass=idle`,
  `TimeoutStartSec=2h`, no `Restart=` (tomorrow's run is the retry). Timer: `OnCalendar=*-*-* 12:30`,
  `Persistent=true`, `RandomizedDelaySec=10min`, `WantedBy=timers.target`.
- [ ] **Step 2: Write `install.sh`** (`set -euo pipefail`): copy `disk_cleanup.py` to
  `~/.local/lib/disk-cleanup/`, the two units to `~/.config/systemd/user/`, run
  `systemctl --user daemon-reload`. It does not enable the timer; the README says to dry-run first.
- [ ] **Step 3: Add the CI job** `laptop` to `.github/workflows/ci.yml`, modelled on `box`:
  `actions/setup-python@v5` with `python-version: "3.10"`, then
  `pip install pytest && cd laptop/disk-cleanup && python -m pytest -q`, then
  `sudo apt-get install -y -qq shellcheck && shellcheck -S warning laptop/disk-cleanup/install.sh`
  (the `box` job installs it the same way).
- [ ] **Step 4: Verify locally:** shellcheck is not installed on the laptop, so run
  `uvx --from shellcheck-py shellcheck -S warning laptop/disk-cleanup/install.sh`; it must exit 0. And
  `systemd-analyze --user verify laptop/disk-cleanup/units/disk-cleanup.service laptop/disk-cleanup/units/disk-cleanup.timer`
  prints no errors about these units.
- [ ] **Step 5: Write `README.md`**: install, `python3 ~/.local/lib/disk-cleanup/disk_cleanup.py --dry-run`,
  enable with `systemctl --user enable --now disk-cleanup.timer`, logs with
  `journalctl --user -u disk-cleanup.service`, uninstall.
- [ ] **Step 6: Commit** the five files and the spec edit:
  `feat(disk-cleanup): systemd units, install script and CI job`.

---

### Task 6: Install and dry-run on the laptop (orchestrator, not a subagent)

- [ ] **Step 1:** `laptop/disk-cleanup/install.sh`, then
  `python3 ~/.local/lib/disk-cleanup/disk_cleanup.py --dry-run`. Show the owner the output: what
  each step would remove. Nothing is deleted.
- [ ] **Step 2:** With the owner's go-ahead, `systemctl --user enable --now disk-cleanup.timer` and
  `systemctl --user start disk-cleanup.service` for one real run; paste
  `journalctl --user -u disk-cleanup.service -n 20` and `systemctl --user list-timers disk-cleanup.timer`.
- [ ] **Step 3:** Push over SSH (the CI workflow change is refused over HTTPS without the
  `workflow` scope), open the PR to `master`, and follow the PR workflow until CI reports.
