# Laptop disk cleanup job: design

Date: 2026-12-19. Status: approved by the owner 2026-12-19.

## Why

On 2026-12-19 the laptop's root filesystem reached 100% (1.6G free of 225G). Most of the space
was data that comes back on its own: Docker images and build cache, the uv download cache, and
Claude Code scratch folders. We freed about 100G by hand. We want a recurring job that keeps
removing this kind of data, and that tells the owner when the remaining space is held by things
that cost something to throw away.

## Goals

- Every day, delete data that regenerates at no real cost (tier 1, below).
- When free space on `/` is below 30G after tier 1, add one todo item that lists the largest
  tier 2 items, so the owner can decide what to delete.
- Run without sudo and without the owner present.

## Non-goals and anti-goals

- The job never deletes tier 2 data. Deleting a Rust `target/` folder or a tagged image without
  warning would cost a rebuild or a pull at a moment the owner did not choose.
- It never force-clears the uv cache. `uv cache clean --force` while a uvx MCP server is running
  can break that server's session.
- It does not touch Docker volumes, running containers, `runs/` or `data/` folders, flatpak or npm.
- It does not send one todo item per run. A full disk that stays full should leave one open item
  that is kept up to date, not a new item every day.

## Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| Tiered: delete free-to-regenerate data, report the rest | Frees less space than deleting everything, but never costs a rebuild | **Picked by the owner** |
| Delete everything regenerable, including `target/` and tagged images | Frees the most space; the next build or `docker run` silently becomes slow | Rejected |
| Report only | Never loses anything; the disk still fills unless the owner acts | Rejected: this is what happened before |

Scheduler: a systemd user timer. The laptop already runs user timers (`hermes-wiki-repos.timer`)
and has no crontab. `Persistent=true` makes a run missed while the laptop was off happen at the
next boot. Cron has no such catch-up, so we do not use it.

## Tier 1: deleted automatically

| Target | Command or rule |
|---|---|
| Docker build cache unused for 3 days | `docker builder prune -f --filter until=72h` |
| Untagged (dangling) Docker images | `docker image prune -f` |
| Containers stopped (exited) for more than 14 days, judged by their finish time | `docker ps -a --filter status=exited`, `docker inspect` for `State.FinishedAt`, then `docker rm` of the old ones |
| uv cache entries no longer used | `UV_LOCK_TIMEOUT=10 uv cache prune`; if the lock is held, skip and log it, and the next run tries again |
| pytest temp folders older than 7 days | entries of `/tmp/pytest-of-$USER` |
| Claude Code scratch folders untouched for 7 days | entries of `/tmp/claude-$UID/s` |

The 3-day filter on the build cache keeps the cache of a build the owner is still working on.

A scratch folder counts as untouched when the newest modification time of **any file inside it**
is more than 7 days ago. A directory's own mtime changes only when an entry is added or removed
directly in it, so a session that keeps rewriting files deeper in the tree would look old by its
folder's mtime alone. The same rule applies to the pytest folders.

If Docker is not running or `docker` is missing, the Docker steps are skipped with a log line.

## Tier 2: reported when free space is below 30G

After tier 1, the job measures free space on `/`. If it is below 30G, it lists the largest of:

- tagged Docker images (`docker image ls`, with size and whether a container uses them)
- Docker volumes that no container uses (`docker system df -v`)
- Rust `target/` folders under `$HOME` (found by the `CACHEDIR.TAG` file cargo writes in them)
- `runs/` and `data/` folders over 1G under `~/TIG`

and puts the top 10 by size into one todo item through `hermes-wiki todo`. The item's id is kept
in `~/.local/state/disk-cleanup/todo-id`. If that item is still open, the job updates it with
`hermes-wiki todo edit` instead of adding another. When free space is back above 30G, the job
leaves the item alone: the owner closes it.

## Output

Each run logs to the journal, one line per step: what it did, how many bytes `/` gained (free space
measured before and after the step), and any error. The last line gives free space before and
after the whole run. `--dry-run` prints what each step would delete and deletes nothing.

One step failing does not stop the others. The run exits non-zero if any step failed, so
`systemctl --user status` shows it. A uv lock skip or a Docker daemon that is not running counts
as a skip, not a failure.

## Where it lives

My call, open to change: hermes-harness, branch `feat/disk-cleanup`, under `laptop/disk-cleanup/`:

- `disk_cleanup.py`: the job, Python standard library only, so it needs no virtualenv
- `units/disk-cleanup.service` and `units/disk-cleanup.timer`: daily, `Persistent=true`, with `Nice=19` and
  `IOSchedulingClass=idle` so a run does not slow the laptop
- tests under `laptop/disk-cleanup/tests/`, run with pytest

The units and the script are copied, not symlinked, by `laptop/disk-cleanup/install.sh`, as
`wiki/install-laptop.sh` does. A symlink as for `chaind.service` would point into a checkout whose
branch changes or a worktree that is deleted after merge. `hermes-wiki todo`
writes through `gh api` (`wiki/hermes_wiki/todotree.py`), and `gh` takes its token from the
desktop keyring over the user D-Bus session, so the job depends on the keyring being unlocked and
needs no ssh agent. The service sets `PYTHONUNBUFFERED=1` so the log reaches the journal as it
happens, and it calls `hermes-wiki`, `uv` and `docker` by absolute path, because
the user manager's `PATH` does not include `~/.local/bin`.

## Left to the builder

- Time of day for the timer.
- The exact text of the todo item, within the limits in the owner's instructions (title at most
  120 characters, at most 15 detail lines).
