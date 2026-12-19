# Laptop disk cleanup

A daily systemd user job that deletes data that regenerates at no real cost and, when free space
on `/` is still below 30G, adds one todo item listing the largest things it will not delete.
The design is in `docs/ai/specs/2026-12-19-laptop-disk-cleanup-design.md`.

## What it does

Tier 1 is deleted every run:

- Docker build cache unused for 3 days, dangling images, containers stopped (exited) for more than 14 days, judged by their finish time.
  If `docker` is missing or the daemon is not running, these steps are skipped.
- uv cache entries no longer used (`UV_LOCK_TIMEOUT=10 uv cache prune`, never `--force`).
- pytest temp folders in `/tmp/pytest-of-$USER` and Claude Code scratch folders in
  `/tmp/claude-$UID/s` whose newest file is more than 7 days old.

The uv step is skipped, not failed, while another uv process holds the cache lock. On this laptop
any open Claude Code session runs a uvx MCP proxy that holds it, so the uv cache is pruned only on
days when no session is open at run time. We observed this on 2026-12-19: `UV_LOCK_TIMEOUT=10 uv
cache prune` exited 2 with "Timeout (10s) when waiting for lock" while `mcp-proxy-for-aws` ran
under uvx.

Tier 2 is only reported, never deleted: tagged Docker images, unused volumes, Rust `target/`
folders under `$HOME`, and `runs/` or `data/` folders over 1G under `~/TIG`. The top 10 go into one
todo item through `hermes-wiki todo`. Its id is kept in `~/.local/state/disk-cleanup/todo-id`, so
the next run edits that item while it is open instead of adding another. If the owner has closed
or removed it, the next run adds a new one. Delete the file to force a new item.

The run exits non-zero if any step failed, so `systemctl --user status disk-cleanup.service`
shows it. A catch-up run at login can start before the keyring is unlocked, so that day's report
fails (`gh` has no token) and the next day retries. A uv lock skip or a stopped Docker daemon is a skip, not a failure.

## Install

```
laptop/disk-cleanup/install.sh
```

This copies `disk_cleanup.py` to `~/.local/lib/disk-cleanup/` and the two units to
`~/.config/systemd/user/`, then runs `systemctl --user daemon-reload`. It does not enable the timer.
We copy rather than symlink, so the installed job does not depend on a checkout or worktree that
may change or be deleted. Re-run `install.sh` after changing anything here.

## First run

Dry-run first; it prints what each step would delete and deletes nothing:

```
python3 ~/.local/lib/disk-cleanup/disk_cleanup.py --dry-run
```

Then enable the timer (daily at 12:30, up to 10 minutes of random delay, catches up after the
laptop was off):

```
systemctl --user enable --now disk-cleanup.timer
```

To test the report, lower or raise the threshold for one run, for example
`--threshold-gib 5000` reports whatever the free space is.

Run it once by hand with `systemctl --user start disk-cleanup.service`.

## Logs

```
journalctl --user -u disk-cleanup.service
```

One line per step with the bytes `/` gained, and a last line with free space before and after.

## Tests

```
cd laptop/disk-cleanup && python3 -m pytest -q
```

Tests never run a real command or touch a real path. CI runs them on Python 3.10.

## Uninstall

```
systemctl --user disable --now disk-cleanup.timer
rm -f ~/.config/systemd/user/disk-cleanup.service ~/.config/systemd/user/disk-cleanup.timer
rm -rf ~/.local/lib/disk-cleanup ~/.local/state/disk-cleanup
systemctl --user daemon-reload
```
