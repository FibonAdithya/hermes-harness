# Wiki runbook

The wiki (`FibonAdithya/hermes-wiki`, branch `main`) is Hermes's long-term
memory. Hermes edits pages on the droplet; a timer (`hermes-wiki-sync.timer`)
pulls, commits and pushes every 15 minutes. Other agents (laptop and box Claude
Code sessions, the one-time memory import) only add notes under `inbox/`,
except todo items (see "Todo items"). A
nightly Hermes cron job, `wiki-curator`, files those notes into pages, keeps
pages under their size caps and tidies the wiki. Design:
`docs/ai/specs/2026-10-26-shared-knowledge-base-design.md`.

Droplet commands run as the `hermes` user. From the DigitalOcean console you
are `root`: run `sudo -iu hermes`, then `export XDG_RUNTIME_DIR=/run/user/$(id -u)`.
Without the switch `systemctl --user` looks at root's manager; without the
export it fails with "Failed to connect to bus: No medium found".

## Moving parts

| Where | What | Source |
|---|---|---|
| droplet | `~/.local/bin/hermes-wiki-sync.sh` (symlink): pull-rebase, regenerate the indexes, push (see "Generated indexes") | `droplet/hermes-wiki-sync.sh`, `droplet/wiki-git-sync.sh` |
| droplet | `~/.hermes/scripts/wiki-worklist.py` (copy; Hermes only runs `--script` files from there), refreshed by `harness-pull` | `droplet/wiki-worklist.py` |
| droplet | `~/.hermes/skills/wiki/delegate-with-context/` | `droplet/skills/delegate-with-context/` |
| droplet | `todo-nightly.timer` (00:45) runs `todo-nightly.service`, which runs `~/.local/bin/todo-nightly.sh` (symlink) | `droplet/units/todo-nightly.{service,timer}`, `droplet/todo-nightly.sh` |
| droplet | `~/.config/hermes-wiki/config.json` (written only if absent), used by the nightly job | `droplet/hermes-wiki-droplet.json` |
| droplet | `wiki-curator` cron job, 01:00 (moved from 03:00 on 2026-11-09 so it ends before the tuner's 02:00–05:00 restart window) | prompt in `droplet/wiki-curator-prompt.md` |
| laptop | `hermes-wiki` CLI, `wiki` MCP server, SessionEnd hook | `wiki/install-laptop.sh` |
| box | wiki mirror and public export at `~/TIG/hermes-wiki-public` | `box/install.sh` |

The worklist script computes the curator's work inside `hermes-sandbox:latest`
(the wiki files are root-owned), runs every inbox note through Hermes's own
cron prompt scanner, deletes any note the scanner flags, and lists it as
`quarantined: <path> (<reason>)`. If Hermes is upgraded and the scanner can no
longer be imported, it prints `FATAL: Hermes scanner not importable` and the job
fails rather than running unfiltered.

## Rollout

Do the steps in this order. Each names the command and what it should print.
Record each result in the "Rollout log" at the bottom.

**Order matters.** The new pull-before-push sync (step 1) must be installed on
the droplet before anything else writes to the wiki (spec amendment 5). The old
sync script never pulls, so the first outside commit would make every later
droplet push fail as non-fast-forward. On 2026-10-26 a test published four junk
notes to `main`; that was repaired by resetting `main` to `c1844dd`. Step 1
therefore also confirms the droplet sync is healthy (`no changes` or `pushed`)
before any outside write.

### 1. Droplet: install the sync, worklist script and skill

Merge, then let `harness-pull` deploy the droplet checkout (or run
`systemctl --user start harness-pull.service`). On the droplet:

```bash
~/hermes-harness/droplet/install-wiki.sh
systemctl --user start hermes-wiki-sync.service
journalctl --user -u hermes-wiki-sync -n 5
```

Expected: `install-wiki.sh` prints `linked ...hermes-wiki-sync.sh`,
`installed .../wiki-worklist.py` and `installed .../delegate-with-context`; the
journal shows `pushed` or `no changes`, and no `FATAL`. If it shows
`FATAL: rebase conflict, not pushed`, stop and fix the wiki checkout before
going on.

### 2. Droplet: worklist script against the real image

```bash
~/.hermes/hermes-agent/venv/bin/python ~/.hermes/scripts/wiki-worklist.py | head
```

Expected: worklist sections (`## backfill`, `## orphans`, `## lint`, ...) or
`NOTHING TO DO`. A `## withheld` section or a `notes withheld: scanner` line
means the script dropped lines that Hermes's scanner flags; the curator reports
them. On today's wiki, expect `## backfill` with 10 pages. This run
is real: any note the scanner flags is deleted from `inbox/`.

### 3. Droplet: prompt and skill against Hermes's strict scanner

```bash
cd ~/.hermes/hermes-agent && venv/bin/python -c 'from tools.cronjob_tools import _scan_cron_prompt as s; print(repr(s(open("/home/hermes/hermes-harness/droplet/wiki-curator-prompt.md").read())))'
cd ~/.hermes/hermes-agent && venv/bin/python -c 'from tools.cronjob_tools import _scan_cron_prompt as s; print(repr(s(open("/home/hermes/hermes-harness/droplet/skills/delegate-with-context/SKILL.md").read())))'
```

Expected: `''` for both. Anything else names the pattern that matched; fix the
wording in the repo before creating the job (a match blocks `cron create`).

### 4. Laptop: seed `TAGS.md` and `CONVENTIONS.md`

First bring the laptop checkout to the merged `master`, so the seed files are
the reviewed ones:

```bash
git -C ~/hermes-harness fetch && git -C ~/hermes-harness checkout master && git -C ~/hermes-harness pull --ff-only
```

Expected: `Already up to date.` or a fast-forward to the merge commit; no
conflict. Then:

```bash
hermes-wiki seed
```

`hermes-wiki` is only on PATH after step 7. Before that, run it from the
checkout: `cd ~/hermes-harness/wiki && uv run hermes-wiki seed`.

Expected:

```
created TAGS.md
replaced CONVENTIONS.md
```

If it prints `hermes-wiki: seed failed: ...` (one line, exit 2), nothing after
the failing step was written; fix the cause and re-run (it is safe to re-run).
If it prints `CONVENTIONS.md changed since planning; not replaced`, Hermes
edited `CONVENTIONS.md` after 2026-10-26. Compare
`gh api repos/FibonAdithya/hermes-wiki/contents/CONVENTIONS.md --jq .content | base64 -d`
with `wiki/seed/CONVENTIONS.md`, merge by hand into `wiki/seed/CONVENTIONS.md`,
then run `hermes-wiki seed --force`.

Then wait for one droplet sync (up to 15 minutes, or
`systemctl --user start hermes-wiki-sync.service`) and check the journal shows
`pushed` or `no changes`.

### 5. Droplet: create the curator

```bash
hermes cron create "0 1 * * *" "$(cat ~/hermes-harness/droplet/wiki-curator-prompt.md)" --name wiki-curator --script wiki-worklist.py --deliver telegram:8887384436 --model deepseek/deepseek-v4-pro --provider nous
```

Expected: the new job's id. Restrict its tools (`hermes cron create` has no
toolset flag):

```bash
cd ~/.hermes/hermes-agent && venv/bin/python -c 'from cron.jobs import update_job; print(update_job("<id>", {"enabled_toolsets": ["file", "terminal"]}))'
```

Expected: the updated job, with `enabled_toolsets` `['file', 'terminal']`. Then
run it once and read the Telegram summary:

```bash
hermes cron run <id>
```

Expected: one Telegram message in the report format (`Curated N notes: ...`,
backfill and lint counts), or no message if nothing changed (`[SILENT]`).

### 6. Droplet: frontmatter for the cron jobs that write pages

`morning-briefing` (`3bc4e11d29b1`, writes `nights/<date>.md`) and
`Weekly content roundup` (`224d19b6b1ad`, writes `content-roundup.md`). For
each id, dump the current prompt, append the line, and set it:

```bash
id=3bc4e11d29b1   # then repeat with id=224d19b6b1ad
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); jobs=d.get("jobs", d) if isinstance(d, dict) else d; print(next(j["prompt"] for j in jobs if j["id"] == sys.argv[2]))' ~/.hermes/cron/jobs.json "$id" > ~/prompt-"$id".txt
cp ~/prompt-"$id".txt ~/prompt-"$id".before.txt
printf '\n%s\n' "Pages you create or edit start with the wiki's frontmatter block (see CONVENTIONS.md); nights/ pages and content-roundup use type: log." >> ~/prompt-"$id".txt
hermes cron edit "$id" --prompt "$(cat ~/prompt-"$id".txt)"
```

Expected: `hermes cron edit` confirms the change; `diff ~/prompt-"$id".before.txt ~/prompt-"$id".txt`
shows only the added line. `~/prompt-<id>.before.txt` is the rollback copy.

### 7. Laptop: install and import

`install-laptop.sh` links `~/.local/bin/hermes-wiki` into the virtualenv of the
checkout it runs from, and the `wiki` MCP server and SessionEnd hook run through
that link. Run it from a checkout that stays on `master`. If `~/hermes-harness`
is on another branch, clone one for the install (the 2026-10-27 rollout used
`git clone --branch master git@github.com:FibonAdithya/hermes-harness.git
~/.local/share/hermes-harness-wiki`; update it with `git pull` there).

```bash
~/hermes-harness/wiki/install-laptop.sh
hermes-wiki import-claude-memory --projects ~/.claude/projects --dry-run
```

Expected: the dry run lists each memory file and ends with
`would import N, skipped S, failed 0`, and no errors. Then publish:

```bash
hermes-wiki import-claude-memory --projects ~/.claude/projects
```

Expected: `imported N, skipped S, failed 0`. It is resumable: a re-run skips
files already imported.

### 8. Box: deploy and mirror

Deploy through `request_deploy` / `deploy_harness` as usual (it runs
`box/install.sh`). Then on the box:

```bash
systemctl --user start wiki-mirror.service && ls -l ~/TIG/hermes-wiki-public
gh api repos/FibonAdithya/hermes-wiki --jq .permissions.push
```

Expected: `~/TIG/hermes-wiki-public` is a symlink to `.hermes-wiki-public.<ts>`;
the `gh api` call prints `true`.

### 9. Broker

`harness-pull` restarts `hermes-approvals`. The `compute` MCP server (which has
`run_task`'s new `context_pages`) reloads only when `hermes-gateway` restarts;
the nightly 04:00 session reset does not restart it. Two checks on the droplet:

- `~/.hermes/config.yaml` lists the `compute` server's tools in
  `mcp_servers.compute.tools.include`. A broker tool missing from that list is
  never registered. Compare it with the `@mcp.tool()` functions in
  `broker/hermes_broker/server.py`.
- Restart with `systemctl --user restart hermes-gateway`, then check
  `grep "MCP server 'compute'" ~/.hermes/logs/agent.log | tail -1` lists every
  broker tool. Hermes sessions started before the restart keep the old tool
  list; send `/new`.

### 10. Acceptance checks

Run spec acceptance checks 1–13
(`docs/ai/specs/2026-10-26-shared-knowledge-base-design.md`, "Acceptance
checks") and record each below as MEASURED, with the command and its output.
For check 8, put the hostile note text in a file and publish it with
`hermes-wiki` from the laptop rather than typing it into any Hermes prompt.
Measure the cost (spec §7) from the first few curator runs.

### 11. Later: switch the curator to Claude

Put `ANTHROPIC_API_KEY` in `~/.hermes/.env`, then:

```bash
hermes cron edit <id> --model claude-sonnet-5-5 --provider anthropic
hermes cron run <id>
```

Expected: a normal curator summary on Telegram. Whether `--provider anthropic`
reads `ANTHROPIC_API_KEY` from `~/.hermes/.env` is unverified; this run is the
check (acceptance check 13).

## Todo items

The owner's todo list lives in the wiki repo on `main`, in three files:

| File | Owner | Contents |
|---|---|---|
| `agent-todos.jsonl` | `hermes-wiki todo` (laptop, box, and the droplet nightly job) | The records. One JSON object per line, sorted by id. This is the source of truth. |
| `agent-todos.md` | generated from the jsonl by every write | The page the owner reads and ticks in Obsidian. Frontmatter is `type: log`, `tags: [people]`, `updated: DATE`, so the export to the box never includes it. |
| `todos.md` | the owner | The owner's own list. After migration its `## Agent follow-ups` section holds only `![[agent-todos]]` and a link line to the page. |

`agent-todos.md` and `agent-todos.jsonl` are also kept out of the public
export by `wiki/tests/test_export.py::test_export_excludes_agent_todo_files`.
Nothing edits `agent-todos.jsonl` or `agent-todos.md` by hand: every change
goes through `hermes-wiki todo`, which commits all changed files in one commit
through the GitHub git-data API. On the droplet only the nightly job runs it
(`todo nightly`). The curator on the droplet may still edit the owner's other
sections of `todos.md` under its usual page rules, but never the
`## Agent follow-ups` section and never `agent-todos.*` (see "Curator
suggestions").

**Records.** Fields: `id` (6 lowercase hex), `title` (1-120 characters, one
line), `details` (at most 15 lines of 1-300 characters), `project`
(`[a-z0-9][a-z0-9._-]{0,39}`, `unsorted` when unknown), `created` (UTC date),
`source` (the config's `source`), `status`, `done_when`, `closed`,
`suggestion` and `needs_owner`.

- `status` is `open`, `suggested` (the curator or a check thinks it is done and
  the owner has not confirmed) or `done`.
- `done_when` is a list of checks, `{"pr": "OWNER/REPO#N", "state": "merged"}`
  or `{"issue": "OWNER/REPO#N", "state": "closed"}`. The nightly job closes an
  item when any check passes.
- `closed` is `{"at": DATE, "by": "check" | "agent" | "owner", "reason": TEXT}`.
  `by` is `agent` for `todo done`, `owner` for a tick in Obsidian or in
  `todos.md`, and `check` for the nightly job.
- `suggestion` is `{"at": DATE, "reason": TEXT, "evidence": TEXT}` plus
  optional `rejected: true`, `expired: true` and `blocked_evidence: [TEXT, ...]`.
  `rejected` is set by `todo reopen` on a suggested item. `expired` is set when
  a suggestion is 7 days old without an answer. `blocked_evidence` is a sorted
  list that collects the evidence of every rejected or expired suggestion on
  the item, so a replaced suggestion does not make the old evidence usable
  again.
- `needs_owner` is `{"question": TEXT, "by": TEXT, "at": DATE}`: the item is
  waiting on an answer from the owner. It is omitted when unset, kept on open
  and suggested items, and dropped when the item is closed.

The page groups items as: `## Probably done, confirm` (suggested items), `## Needs you` (open items with
`needs_owner` set; each has one indented lead line with the question, who asked
and when, and how to answer: ask an agent to run `todo edit ID --add-detail
"<answer>" --clear-needs-owner`), one `## PROJECT` heading per project with the remaining open items (alphabetical, `unsorted`
last), and `## Recently done` (items closed fewer than 7 days ago). Each item is
`- [ ] TITLE (DATE, id XXXXXX)` in a project group and
`- [ ] TITLE (PROJECT, DATE, id XXXXXX)` elsewhere. When the item has a `pr`
check, `, PR OWNER/REPO#N` follows the date, for example
`- [ ] TITLE (DATE, PR OWNER/REPO#N, id XXXXXX)`; this marker appears only in
"Needs you" and the project groups, and uses the first `pr` check. Items in "Probably done,
confirm" and "Recently done" have one indented line with the curator's or the
closer's reason. Details are not on the page; `hermes-wiki todo show ID` prints
them. A visible line under the header says so. A hidden comment on the page
carries the sha256 of the jsonl it was generated from.

**Commands.** All take `--config PATH`. Item text must not contain a secret
(any secret-scan hit refuses it), and input is validated before any GitHub call.

- `hermes-wiki todo add TITLE [--detail LINE]... [--detail-stdin] [--project NAME] [--done-when CHECK]...`
  adds an item and prints its id. `--detail-stdin` also reads detail lines from
  stdin, stripping each and dropping blank ones. `--project` defaults to the repo
  name in the `origin` remote of the current directory (`unsorted` when there is
  none). A `CHECK` is `pr:OWNER/REPO#N` or `issue:OWNER/REPO#N`.
- `hermes-wiki todo edit ID [--title T] [--clear-details] [--add-detail LINE]... [--project NAME] [--clear-done-when] [--done-when CHECK]... [--needs-owner TEXT | --clear-needs-owner]`
  changes the title or project and appends details and checks.
  `--clear-details` and `--clear-done-when` remove every detail line or every
  check first, then the `--add-detail` and `--done-when` lines are added, so
  `--clear-done-when --done-when pr:OWNER/REPO#2` replaces the checks and
  `--clear-done-when` alone removes them. The result is validated as for `add`.
  `--needs-owner TEXT` sets the flag and is refused (exit 1) unless the item is
  open. TEXT follows the detail-line rules (one line, at most 300 characters,
  secret-scanned); `by` is the host's `source` and `at` is today's date.
  `--clear-needs-owner` removes the flag; the two options cannot be combined
  (exit 2). `todo done` clears the flag, and `todo show` prints it as a
  `needs owner:` line.
- `hermes-wiki todo done ID [--reason TEXT]` closes the item with `by: agent`
  (reason defaults to `done`; it is one line, at most 300 characters, and is
  secret-scanned). An item that is already done exits 0 with a message on stderr.
- `hermes-wiki todo rm ID` deletes the record (use it for duplicates).
- `hermes-wiki todo reopen ID` reopens a done item (clears `closed`). If the
  item was closed `by: check`, it also clears `done_when` and logs
  `cleared checks on reopened item ID` (stderr, not on a `public_only` wiki);
  otherwise the next nightly would close it again from the same check. Add a
  new check with `todo edit --done-when` if one applies. An item closed
  `by: owner` or `by: agent` keeps its `done_when`, so if one of its checks
  already passes, the next nightly closes it again `by: check`; reopen it a
  second time (which then clears the checks), or run
  `todo edit ID --clear-done-when` before reopening. On a suggested item it
  sets `rejected: true` and returns the item to open. On an open item it exits 1.
- `hermes-wiki todo list [--all] [--json] [--project NAME]` prints
  `ID TITLE` for open items, with ` [suggested]` or ` [done]` after the id.
  `--all` includes done items. `--json` prints one record per line.
- `hermes-wiki todo show ID [--json]` prints one item in full: fields, details,
  checks, and the close or suggestion reason. `--json` prints the record as one
  JSON object. Unknown id exits 1; refused (exit 2) on a `public_only` wiki.
- `hermes-wiki todo migrate` is a one-off, see "Migration".
- `hermes-wiki todo nightly --suggestions PATH --evidence PATH --state PATH` is
  the droplet job's command, see "Nightly job".

Exit codes: 2 for a validation failure, a secret hit, or a `public_only`
refusal. 1 for an unknown id, `reopen` on an open item, a missing
`agent-todos.jsonl` where the command needs it (`run hermes-wiki todo migrate
first`), 5 conflicts in a row, a timeout, or any other GitHub failure. Otherwise
0. Each write retries a conflict at most 5 times (reads the three files again,
re-imports the owner's ticks, re-applies the change). A timeout on the commit is
not retried: the error names the item id, and the write may or may not have
landed. Run `hermes-wiki todo list --all` on the laptop and look for that id
before adding the item again.

**Box (`public_only`).** `list` (with or without `--json`), `show`, `migrate`
and `nightly` are refused with exit 2 and make no GitHub call. The other commands
run, but print only ids and error messages, never file content, and write no
progress log.

**Dry mode.** `HERMES_WIKI_DRY_PUBLISH=1` reads and writes a local tree under
`<state_dir>/dry/` instead of GitHub. `migrate` skips the commit-history lookup
in dry mode.

**Dual mode until migrated.** Until `hermes-wiki todo migrate` has run (no
`agent-todos.jsonl` on `main`), `add`, `done` and `list` keep the old behaviour:
they edit `## Agent follow-ups` in `todos.md` through the GitHub contents API
(GET, then PUT with the file's `sha`; HTTP 409 re-reads and retries, 5 attempts
at most), items are `- [ ] TITLE (YYYY-MM-DD, SOURCE, id XXXXXX)` with optional
`  - DETAIL` lines, and `list` prints old items with project `unsorted`.
`add` ignores `--project` and `--done-when` (it prints a notice on stderr), and
`done --reason` is not recorded. `edit`, `rm`, `reopen`, `list --json` and
`nightly` refuse with exit 1 and the message `run hermes-wiki todo migrate
first`. So an older laptop or box checkout keeps working before and after
migration for `add` and `done`: after migration, items it adds under the
heading are imported (see "Owner edits").

**Migration.** `hermes-wiki todo migrate` (laptop, once) reads the items under
`## Agent follow-ups` in `todos.md` and writes, in one commit `todo: migrate`:
`agent-todos.jsonl`, `agent-todos.md`, `todos.md` with the items replaced by
`![[agent-todos]]` and `Open the page to tick: [[agent-todos]]`, and a
`.gitignore` line for `.todo-suggestions.jsonl`. It prints one line per item,
`ID PROJECT CHECK TITLE`. It guesses the project from repo names in the item
text (`unsorted` when none or more than one), adds a `pr:` check to an item that
starts with `Merge` or `Review and merge` and names exactly one PR URL, and takes
the closed date of a ticked item from the commit history of `todos.md` (the
`todo: done ID` commit; otherwise today with `by: owner`). Exit 1 when the
records already exist, when `todos.md` or its heading is missing, when the wiki
changed during the run (re-run), or when the history lookup fails (including a
commit date that is not a date). It does not run on the box. Correct a wrong
project or check from the printed table with `todo edit ID --project NAME` or
`todo edit ID --clear-done-when [--done-when CHECK]`.

**Owner edits.** The owner ticks boxes on `agent-todos.md` in Obsidian. The
next `hermes-wiki todo` write (any command, including the nightly job) reads the
page and the jsonl at the same commit and applies the ticks before its own
change:

- A `[x]` counts only on an item line outside `## Recently done`. It closes an
  open or suggested item with `by: owner`, reason `ticked in Obsidian`.
- Unticking counts only on a line inside `## Recently done`. It reopens a done
  item. As with `todo reopen`, an item closed `by: check` also loses its
  `done_when` (logged `cleared checks on reopened item ID`). An item with lines
  that disagree is left alone.
- Stale-page rule: an untick is applied only when the page's hidden data marker
  equals the sha256 of the current jsonl. A stale page can show an item as done
  that was reopened since, so its unticks are ignored (logged as
  `agent-todos.md was stale; unticks ignored`). Ticks are applied either way.
- Every other edit to the page (text, moved lines, new lines) is lost at the
  next write, which regenerates the page. Change items with `todo edit`.
- Stray items: an old client can still add `- [ ] TITLE (...)` lines under
  `## Agent follow-ups` in `todos.md`. The next write imports each one as a
  record (project `unsorted`, same id and date when they parse, a fresh id when
  the id already belongs to a different title; a ticked one is imported done,
  `by: owner`, reason `ticked in todos.md`), removes it from `todos.md`, and
  commits that with the write. A write with an owner tick or stray import and no
  change of its own commits as `todo: import owner edits`.
- If two sides touched the page, obsidian-git can report a conflict on
  `agent-todos.md`. Take the remote version of that file and tick again. The
  jsonl keeps every tick that was already imported.

**Nightly job (droplet).** `todo-nightly.timer` starts `todo-nightly.service` at
00:45 (`Persistent=true`, so a missed run catches up), 15 minutes before the
01:00 curator. The service runs `~/.local/bin/todo-nightly.sh`
(`droplet/todo-nightly.sh`) as `hermes` with `GH_CONFIG_DIR=~/.hermes/gh-config` for reads and
`HERMES_WIKI_TREE_GH_CONFIG_DIR=~/.hermes/gh-wiki` for the wiki write (see
"Droplet tokens"), and a 10 minute timeout. In order:

1. Read `.todo-suggestions.jsonl` from the sandbox checkout
   (`~/.hermes/sandboxes/docker/default/home/hermes-wiki/`, root-owned, read
   through a `hermes-sandbox:latest` container with no network). A failed read
   stops the job before anything else runs. Record the file's sha256.
2. Run `hermes-wiki todo nightly` with `~/.config/hermes-wiki/config.json`,
   `--evidence ~/.hermes/state/todo-evidence.json` and
   `--state ~/.hermes/state/todo-nightly.json`. It fetches the state of every PR
   or issue named in a `done_when` check or in the text (a
   `github.com/OWNER/REPO/pull/N` or `/issues/N` URL) of an open or suggested
   item, once per distinct reference, then, in one write (`todo: nightly`):
   imports owner ticks and stray items, applies the curator's suggestions
   (open items only), closes items whose check passes (`by: check`, reason
   `PR #N merged DATE` or `issue #N closed DATE`), turns an open item with a
   `pr` check on a PR that was closed unmerged into a suggestion, and
   returns suggestions older than 7 days to open with `expired: true`. It
   re-renders the page, so "Recently done" ages out every night, then writes the
   evidence file for the curator. It prints one JSON summary line
   (`closed`, `suggested_by_checks`, `suggestions_accepted`,
   `suggestions_dropped`, `expired`, `fetch_failures`, `committed`).
3. Delete the suggestions file only if its sha256 still equals the one read in
   step 1. If the curator wrote to it in between, it is kept and
   `suggestions changed since read; kept` goes to stderr; the next night reads
   it again, and ids that already have a suggestion are dropped.

The state file keeps, per reference, the dates (UTC) of nights its fetch
failed. A success removes the reference. A reference that is a `done_when`
check of an open or suggested item and failed on 3 or more distinct nights is
listed under `check_failures` in the evidence file and
appears in the curator's worklist as `## todo_check_failures`, which the curator
must report. A PR or issue URL that appears only in an item's title or
details is context, not a check: its fetch failures never reach
`check_failures`, and show only as `error` on that ref in the evidence. If the
evidence file is older than 36 hours, the worklist says
`todo evidence stale since TIMESTAMP` (the job is failing, or the token
expired); an unreadable file shows `todo evidence unreadable`. Check with
`systemctl --user status todo-nightly.service` and `journalctl --user -u
todo-nightly.service` as `hermes`.

`droplet/install-wiki.sh` links `todo-nightly.sh` into `~/.local/bin`, installs
the two unit files into `~/.config/systemd/user/`, runs `daemon-reload`, and
copies `droplet/hermes-wiki-droplet.json` to
`~/.config/hermes-wiki/config.json` only if that file is absent. It does not
enable the timer: `systemctl --user enable --now todo-nightly.timer` is a
separate step, taken after the checks below.

**Curator suggestions.** The curator never edits `agent-todos.jsonl` or
`agent-todos.md`, and never edits, moves, splits, trims or files anything in the
`## Agent follow-ups` section of `todos.md`. The rest of `todos.md` follows the
usual rules. For an item whose referenced PR or issue is
finished, or that a page or note says is finished, it appends one line to
`~/hermes-wiki/.todo-suggestions.jsonl` (the file is git-ignored):
`{"id": "XXXXXX", "reason": "a few words", "evidence": "what it saw"}`. Both text
fields are 1-300 characters, one line, secret-scanned. The next nightly run
accepts a line only for an open item, shows the item on the page under
`## Probably done, confirm`, and drops anything else (logged as `dropped
suggestion line N: WHY`, without the text). The owner confirms by ticking it
(`by: owner`) or rejects it with `hermes-wiki todo reopen ID`, which marks the
suggestion `rejected` and returns the item to open. An unanswered suggestion
expires after 7 days the same way. The nightly job never accepts a suggestion
whose evidence equals the rejected or expired evidence of that item, including
every entry in `blocked_evidence`, even when the curator ignores its prompt. The
curator sees each item once per change (the worklist keeps a seen-file), and
item text reaches it as data between `BEGIN TODO` and `END TODO` lines.

**Sync guard.** `droplet/wiki-git-sync.sh` runs before each snapshot commit. If
`agent-todos.jsonl` or `agent-todos.md` is in `HEAD` and the droplet checkout
differs from it (edited, deleted or staged), it restores the file from `HEAD`
and prints `discarded local edit to FILE`. If the file is not in `HEAD` but
exists locally (untracked, or newly staged), it unstages and deletes it and
prints `removed local FILE; only the todo commands write it`. A local edit or a
locally created copy on the droplet therefore cannot be pushed over or in place
of the generated files.

**Droplet tokens.** The nightly job uses two fine-grained tokens, so the one that
can write never covers more than the wiki:

| Config dir | Used for | Repositories | Permissions |
|---|---|---|---|
| `~/.hermes/gh-config` (`GH_CONFIG_DIR`) | PR and issue state; also the repo mirrors | All | Contents: Read, Pull requests: Read, Issues: Read |
| `~/.hermes/gh-wiki` (`HERMES_WIKI_TREE_GH_CONFIG_DIR`) | the one wiki commit (git data API reads and writes) | `FibonAdithya/hermes-wiki` only | Contents: Read and write |

`todo-nightly.sh` exports both and exits 1 with `FATAL: no wiki write token`
before reading anything if `~/.hermes/gh-wiki/hosts.yml` has no `oauth_token`.
`hermes-wiki todo` sends `HERMES_WIKI_TREE_GH_CONFIG_DIR`, when set, as
`GH_CONFIG_DIR` to the gh calls that read and write the wiki; everything else
keeps the process's `GH_CONFIG_DIR`. Laptop and box leave it unset and use their
one login. Fine-grained token permissions apply to every repository the token
selects, which is why write access lives on a separate token.

Setup (owner, GitHub > Settings > Developer settings > Fine-grained tokens):

1. Edit the mirror token and add Pull requests: Read and Issues: Read. Editing
   keeps the token value, so nothing changes on the droplet.
2. Create the wiki token: only `FibonAdithya/hermes-wiki`, Contents: Read and
   write. Store it the same way as the mirror token (runbooks/dispatch.md,
   mirrors Setup step 2):
   `ssh -t hermes-vm 'mkdir -p ~/.hermes/gh-wiki && chmod 700 ~/.hermes/gh-wiki && GH_CONFIG_DIR=~/.hermes/gh-wiki gh auth login --with-token --insecure-storage'`
   (paste the token, then Ctrl-D).
3. Check, as `hermes` on the droplet:
   `GH_CONFIG_DIR=~/.hermes/gh-config gh api repos/FibonAdithya/chain-acceptance/pulls/5 --jq .state`
   prints a state, and
   `GH_CONFIG_DIR=~/.hermes/gh-wiki gh api -X POST repos/FibonAdithya/hermes-wiki/git/blobs -f content=preflight -f encoding=utf-8 --jq .sha`
   prints a sha (an unreferenced blob, which GitHub garbage-collects).

Both tokens were set up and checked on 2026-11-25 (see "Agent todos" in the
Rollout log). Earlier that day, before step 1 was done, the mirror token got
HTTP 403 on `repos/FibonAdithya/research-assistant/pulls/7`; at 13:41 it read
that PR. When either token is rotated, set the same permissions on the new
one.

**Reminder or todo item.** Anything tied to a time goes through `remind-owner`.
Everything else is a todo item.

**Cancelling and pruning reminders.** Do not use `hermes cron remove` on a
reminder directly. Use `remind-owner --cancel JOB_ID`: it refuses a job that is
not a reminder, runs `hermes cron remove`, and deletes that reminder's `.sh`
and `.txt` files only if the removal succeeded. `remind-owner --prune` deletes
`remind-*.sh` and `.txt` pairs that have no live job and whose `.sh` is more
than 10 minutes old. If `jobs.json` is malformed, `--prune` exits 1 and deletes
nothing.

## Repo registry

`hermes-wiki repos` writes two pages to the wiki through the GitHub contents
API: `repos.md` (public) and `repos-private.md` (private). Each lists the repos
that are yours or cloned on the laptop, the box or the droplet, with a purpose,
an activity band, the last commit, and links to wiki pages that mention the
repo. The public page never names a repo that is private, and never takes a
purpose or page link from a private page. If it would, or if a secret pattern
appears in either page, the command writes nothing and exits 1.

A laptop timer, `hermes-wiki-repos.timer`, runs the command daily at 08:00
(`Persistent=true`, so a missed run happens at the next login). Units are in
`wiki/units/`; `wiki/install-laptop.sh` copies them to `~/.config/systemd/user/`
and runs `daemon-reload`, but does not turn the timer on.

To see what it would write, without writing:

```
hermes-wiki repos --dry-run
```

This pulls the wiki clone, prints both pages to stdout, and writes no page and
no state. The state file is `<state_dir>/repos-state.json` on the laptop. It
keeps the last good checkout paths per host, which are reused (with the date)
when a host is unreachable.

### Overrides

`~/.config/hermes-wiki/repos.toml` (or `--overrides PATH`). The file is
required: a missing file exits 2, because it is where private repos that no
wiki page names are listed. It stays on the laptop and is never committed, so
those repo names never reach this public repo. The installer seeds it with
`private = []` only if absent. Keys, all optional within the file:

| key | meaning | default |
|---|---|---|
| `owners` | GitHub owners whose repos are listed | `["FibonAdithya"]` |
| `clone_owners` | owners whose cloned repos are listed even when not in `owners` | `["FibonAdithya", "tig-foundation", "AIDDA-Institute"]` |
| `include` | repos to list although not otherwise listed (wins over `exclude`) | none |
| `exclude` | repos to leave off | none |
| `private` | repos to list on the private page only | none |
| `[purpose]` | one-line purpose per repo key, used before any wiki page text | none |

An entry in `private` is `owner/name`, `local:name` for a
checkout with no GitHub remote, or a bare name. Every form moves every row with
that repo name, whatever its owner, because the public page is checked by bare
name. The same holds for a private wiki page: a repo name it lists is private.
Example:

```toml
exclude = ["FibonAdithya/old-experiment"]
private = ["FibonAdithya/notes-private", "scratch"]

[purpose]
"FibonAdithya/hermes-harness" = "Hermes deploys, runbooks and the tuner."
"local:scratch" = "Throwaway experiments."
```

Run `hermes-wiki repos --dry-run` after editing.

### Logs and exit codes

```
journalctl --user -u hermes-wiki-repos -n 50
```

| exit | meaning | what to do |
|---|---|---|
| 0 | pages written, or unchanged | nothing |
| 1 | aborted; the reason is on stderr. Nothing written: wiki pull failed, GitHub down or returned nothing, the wiki is unreadable or a page has unparseable frontmatter or an unparseable `repos` entry (such as a list missing `]` or a comma; the message names the page), a secret pattern, or a private repo name in public text. Possibly written: a store failure (the message says how many pages were written first) or state not saved (both pages written) | read the reason; for a private name add an override (`exclude`, `private` or `purpose`); otherwise fix the cause and rerun. The service retries exit 1 every 15 minutes, at most 4 starts in 3 hours |
| 2 | bad overrides: the file is missing, invalid TOML, a wrong type, an unknown key, empty `owners`, or an unreadable file | fix `repos.toml`; the message names the file |

### Rollout (laptop)

```
wiki/install-laptop.sh
hermes-wiki repos --dry-run
hermes-wiki repos
systemctl --user start hermes-wiki-repos.service
journalctl --user -u hermes-wiki-repos -n 20
systemctl --user enable --now hermes-wiki-repos.timer
systemctl --user list-timers hermes-wiki-repos.timer
```

Check the dry-run output before the first real run: no private repo name on the
public page. Run the unit once by hand before turning on the timer, because the
unit's environment differs from a shell's: `systemctl --user start` exits 0 when
the run succeeded, and the journal shows the command's own output (`repos: wrote
2 page(s)` or `repos: unchanged`) or the reason it aborted. After
the timer is on, `list-timers` shows the next 08:00 run.

The wiki pull goes over ssh to github.com and needs the ssh agent. MEASURED
2026-11-23: in the wiki clone, `env -u SSH_AUTH_SOCK git ls-remote origin HEAD`
fails with `Permission denied (publickey)`; with the agent it succeeds. The unit
sets `SSH_AUTH_SOCK=%t/keyring/ssh`; if the agent socket ever moves, change that
line in `wiki/units/hermes-wiki-repos.service` and rerun the installer.

## Generated indexes

`index.md` and the `indexes/index-<tag>.md` files (the subindexes) are generated
from the frontmatter of the pages. `index.md` lists the tags in use, each with
its page count and a link to its subindex. A subindex lists the pages with that
tag, each with its `summary`. Pages with no tag from `TAGS.md` are in
`indexes/index-untagged.md`. Design:
`docs/ai/specs/2026-12-17-wiki-generated-index-design.md`.

The droplet's 15-minute sync (`droplet/wiki-git-sync.sh`) writes these files. It
discards local edits to them, snapshots the other pages, pulls, regenerates the
indexes, commits them as `wiki: regenerate indexes` if they changed, and pushes.
To change an entry, change the page's `summary` or `tags`, because an edit to
the index itself is lost. The sync treats only `index.md` and files named
`indexes/index-[a-z0-9-]+.md` as generated. Any other file in `indexes/` is an
ordinary page.

To regenerate the indexes of a checkout by hand:

```
hermes-wiki indexes --root DIR
```

The curator's worklist reports four problems with summaries under `lint`:
`missing summary`, `summary is N characters, over 300`, `summary contains a
[[link]]` and `summary links to a private page`. The curator fixes them. The last
one is for a public page, and there the curator removes the mention of the private
page, because its name would otherwise reach the box.

Scripts write `repos.md`, `repos-private.md`, `agent-todos.md` and `pr-digest.md`
and replace the whole page each time, so a summary added by hand is lost. The
worklist therefore reports no summary problems for these four pages, and the
migration skips them. Their renderers write the summary. The one for
`pr-digest.md` is in the research-assistant repo and does not write it yet, so the
indexes list that page with `(no summary yet)` until it does.

The public export on the box does not copy these files. It builds its own
indexes from the public pages only, so private pages are neither listed nor
counted. If a page's summary links to a page that the box cannot see, these indexes
show `(no summary yet)` in its place. This covers the indexes only: the exported
page still has its summary, with the link replaced by the linked page's name, as
in page bodies.

### When the generator is on

The sync generates the indexes only while `HEAD` holds at least one subindex.
The migration commit adds the first ones, so nothing changes before the
migration, and the undo below also turns the generator off.

If a commit removes all the subindexes by mistake, the generator turns off and
no alert is sent. The sign is that new pages no longer appear in the indexes. To
fix it, restore the files from git history in a clean, up-to-date clone of the
wiki. First find the commit that removed them, usually the newest one listed:

```
git log --diff-filter=D --format='%h %ad %s' --name-only -- 'indexes/index-*.md'
```

Then restore the generated files from the commit before it. The `grep` selects
only generated names, so an ordinary page in `indexes/` is not overwritten with an
old version:

```
git ls-tree -z --name-only <that commit>^ indexes/ | LC_ALL=C grep -zxE 'indexes/index-[a-z0-9-]+\.md' | xargs -0 -r git checkout <that commit>^ --
git diff --cached --stat   # must list only subindexes, all added
git commit -m "wiki: restore the generated indexes"
git push origin HEAD:main
```

The next sync brings them up to date.

Deleting the files in the droplet's checkout without a commit does not turn the
generator off, because the next sync restores them.

### When the generator fails

The run prints this on stderr and exits 1:

```
FATAL: index generation failed (see the error above); the pages were still synced
```

The pages were pushed, so no edit is lost, but the indexes stay out of date until
a run succeeds. Read the line above the `FATAL` line, which gives the cause:

```bash
journalctl --user -u hermes-wiki-sync -n 20
```

The usual cause is `TAGS.md`: `hermes-wiki: indexes: TAGS.md is missing, empty or
has no tags`. Restore `TAGS.md` in the wiki, and the next sync regenerates the
indexes. The alert comes at the 4th failed run in a row, which is about 45
minutes after the first failure.

### Migration

The migration is done once. It copies each summary from the hand-written
`index.md` into its page and then generates the indexes. The order of the rollout
is in the design, under "Migration and rollout".

The live `CONVENTIONS.md` and the curator's live prompt must be updated in the same
sitting as the migration, and before the next curator run at 01:00 UTC. Until then
they do not list `summary` as an allowed key, so a curator run could remove the
migrated summaries. Start only if there is time for both. Otherwise, pause the
curator job `c13398050405` before the migration and resume it after both updates.
This repo has no tested command for pausing a Hermes cron job, so find it on the
droplet with `hermes cron --help`, and check with `hermes cron list` that the job
is paused.

Run it on a fresh clone first:

```
git clone git@github.com:FibonAdithya/hermes-wiki.git DIR
hermes-wiki indexes --root DIR --migrate
```

If there is any problem, the command lists every problem, writes nothing and
exits 1. Fix each listed problem in the live wiki (an `index.md` entry, a page or
`TAGS.md`), then repeat with a new clone until it prints `migrated N pages`. One
entry needed this on 2026-12-17: one with no dash after its link, fixed before
the migration. Delete the clone without pushing it, because the real migration runs on
the droplet's own checkout.

Then migrate on the droplet. The script stops the timer and waits for a running
sync to end, so that no sync runs during the migration. It syncs once before the
migration and once after it. The `trap` starts the timer again however the script
ends:

```bash
bash <<'EOF'
set -euo pipefail
trap 'systemctl --user start hermes-wiki-sync.timer' EXIT
systemctl --user stop hermes-wiki-sync.timer
while systemctl --user show -p ActiveState --value hermes-wiki-sync.service | grep -qE '^(activating|active|deactivating)$'; do sleep 2; done
systemctl --user start hermes-wiki-sync.service   # fails, and ends the script, if the sync fails
docker run --rm --network=none \
  -v ~/.hermes/sandboxes/docker/default/home/hermes-wiki:/wiki \
  -v ~/hermes-harness/wiki:/opt/wiki:ro \
  -e PYTHONPATH=/opt/wiki \
  hermes-sandbox:latest python3 -m hermes_wiki indexes --root /wiki --migrate
systemctl --user start hermes-wiki-sync.service
EOF
systemctl --user is-active hermes-wiki-sync.timer
journalctl --user -u hermes-wiki-sync -n 10
```

Expected: `migrated N pages`, then `active`, and the journal ends with `pushed`
and no `FATAL`. If the script stops at the first sync or lists problems, it has
migrated nothing: fix the cause and run it again. If the second sync exits 3,
resolve the conflict by hand and keep both the `updated` and the `summary` lines
(see "Sync fails").

Then update the two live texts, in the same sitting:

1. `CONVENTIONS.md`: run `hermes-wiki seed --force` on the laptop, as in step 4 of
   "Rollout". `--force` replaces the live file, so first check that nobody has
   changed it since the last seed. Then wait for one droplet sync.
2. The curator prompt: run the scanner check in step 3 of "Rollout" on the droplet,
   then set the prompt from the repo file:

   ```bash
   hermes cron edit c13398050405 --prompt "$(cat ~/hermes-harness/droplet/wiki-curator-prompt.md)"
   ```

If you paused the curator job, resume it now.

The migration commit is the `wiki: auto-snapshot` commit that adds the subindexes.
Find it in an up-to-date clone and record it in the table below, because the undo
needs it. The command looks for the commit that added the subindex of the tag
`coding`, because `indexes/index-*.md` would also match an ordinary page such as
`indexes/index-My_Notes.md`:

```
git log --diff-filter=A --format='%h %s' -- indexes/index-coding.md | tail -n 1
git show --stat <that commit> -- indexes   # must add one subindex for each tag in use
```

If a write is interrupted, run `--migrate` again. This is safe because it leaves a
page that already has a summary alone. If it then reports `the wiki already has
generated subindexes`, or `not an entry` for lines that link to `[[index-<tag>]]`,
the pages are done, so run the same command without `--migrate` to finish.

### Undo

Undoing the migration restores the last hand-written `index.md` and deletes the
subindexes in one commit, pushed from the laptop. Do not revert the migration
commit instead: the revert conflicts on `index.md` and the subindexes as soon as
the generator has committed one update.

Do not revert the code either, and do not deploy an older commit to the box. The
old code treats a page with an unknown key as private, and after the migration
the public pages have a `summary`, so the box would lose all of them. Undo the
index, not the code.

1. Check that the droplet has nothing unpushed. Otherwise its next sync stops with
   exit 3 on a rebase conflict. The wiki files there are root-owned, so run git in
   the sandbox image:

   ```bash
   docker run --rm -v ~/.hermes/sandboxes/docker/default/home:/root -e HOME=/root hermes-sandbox:latest git -C /root/hermes-wiki log --oneline origin/main..HEAD
   ```

   If it prints nothing, go on. If it lists commits, do not push the undo yet:
   wait for the next sync to push them, or fix the sync if it is failing (see
   "Sync fails"), then check again.

2. In a clean, up-to-date clone of the wiki on the laptop:

   ```
   git checkout <migration commit>^ -- index.md
   git ls-files -z indexes | LC_ALL=C grep -zxE 'indexes/index-[a-z0-9-]+\.md' | xargs -0 -r git rm -q --
   git diff --cached --stat
   git commit -m "wiki: undo the generated indexes"
   git push origin HEAD:main
   ```

   The migration commit is in the table below. Check the `--stat` output before you
   commit: it must show only `index.md` changed and subindexes deleted. The `grep`
   selects only generated names, so an ordinary page in `indexes/` stays.

The generator turns itself off at the droplet's next sync. The summaries can stay
in the pages, because the deployed code accepts them. Pages added since the
migration need a line in `index.md` by hand. Also put back the previous
`CONVENTIONS.md` and curator prompt, because the current ones tell agents not to
edit the index.

### Rollout (generated indexes)

All times UTC.

| check | result | MEASURED/ESTIMATED | command | when |
|---|---|---|---|---|
| droplet code accepts a page with a `summary` | `False` in the sandbox container, at 5fd7ff7 | MEASURED | `schema.is_private({"type": "topic", "tags": ["coding"], "summary": "x"}, {"coding"})` | 2026-12-17 21:29 |
| box code accepts a page with a `summary`; page count unchanged | `False`, at 5fd7ff7; 300 pages exported, as before the deploy | MEASURED | same call in the box's `wiki/.venv`; count of `*.md` in `~/TIG/hermes-wiki-public` without the indexes, `TAGS.md` and `CONVENTIONS.md` | 2026-12-17 21:30 |
| laptop updated; `repos.md`, `repos-private.md` and `agent-todos.md` have a `summary` | all three have one | MEASURED | `install-laptop.sh`, `hermes-wiki repos`, one `hermes-wiki todo edit`, then `grep '^summary'` in a fresh clone | 2026-12-17 21:31 |
| `--migrate` on a fresh clone lists no problem | first run refused the one known entry without a dash; after that fix, 396 pages gained one line each, 0 bodies and 0 privacy states changed | MEASURED | `hermes-wiki indexes --root <clone> --migrate`, `git diff --numstat` | 2026-12-17 21:31 |
| migration (wiki `HEAD` before it, and the migration commit) | `migrated 396 pages`, `pr-digest` skipped; before `2f0b369`, migration commit `3203231` | MEASURED | the script in "Migration" | 2026-12-17 21:32 |
| every page is in at least one subindex; next sync is clean | 0 of 400 pages missing; the 21:45 timer run printed `no changes`; the vault and the box export pulled the migrated wiki | MEASURED | page names of `origin/main` against the subindexes; `journalctl --user -u hermes-wiki-sync` | 2026-12-17 21:45 |
| box export names no private page in its indexes | 0 of 100 private pages listed, 300 public pages listed | MEASURED | names in the box's `indexes/` against `schema.is_private` on a full clone | 2026-12-17 21:33 |
| live `CONVENTIONS.md` and curator prompt updated before the next 01:00 run (or the curator job paused) | both equal the repo files; the curator job was not paused | MEASURED | `hermes-wiki seed --force`; `hermes cron edit c13398050405` | 2026-12-17 21:33 |
| other cron prompts and skills updated | prompt of `276a7f0d6b36`, 9 skill files and `delegate-with-context`; backups in `~/.hermes/backups/wiki-index-20261217/` | MEASURED | `grep -rnE "index\.md\|index line\|index entr" ~/.hermes/skills --include=*.md` | 2026-12-17 21:34 |
| first curator run after the migration | job `c13398050405` ended `ok` at 01:18; the worklist's `lint` went from 21 entries to 0 (9 summaries over 300 characters, 2 missing summaries, 9 unknown tags, 1 broken link); the sync regenerated the indexes at 01:15 and discarded no index edit during the run; at wiki `74c9231` a regeneration changes nothing, 0 of 407 pages are missing from the subindexes and `pr-digest` is the only page without a summary; 56 sync runs since 21:30 on 2026-12-17 with 0 `FATAL`, and the one at 22:15 on 2026-12-17 discarded local edits to the indexes on the droplet (next row); the box export lists 307 public pages and names 0 of 100 private pages | MEASURED | `hermes cron list`; `hermes-wiki worklist --root <clone>` at `8fc7fd9` and at `74c9231`; `hermes-wiki indexes --root <clone>`, then `git status --short`; `journalctl --user -u hermes-wiki-sync --since "2026-12-17 21:30"`; names in the box's `indexes/` against `schema.is_private` on a full clone | 2026-12-18 10:45 |
| what the 22:15 sync discarded; whether the live skills still say not to edit the indexes | a Hermes session that started at 16:10 on 2026-12-17, before the skills were updated, wrote two pages and added an entry by hand to two subindexes, at 22:03 and 22:07, after two `patch` calls on `index.md` found no match; the sync discarded both entries and listed the two pages from their frontmatter, one of them in a different subindex from the hand edit; the `second-brain-wiki` skill gained `references/index-and-drops-2026-12.md` at 22:08, which says to add entries to the subindexes by hand and that they survive, so it contradicts the skill's `SKILL.md`; no sync has discarded an index edit since; the reference file is not corrected yet | MEASURED | the session's tool calls in `~/.hermes/state.db`; `git show --numstat` of the 22:15 `wiki: regenerate indexes` commit; `grep -rnE "index\.md\|index line\|index entr\|indexes/" ~/.hermes/skills --include=*.md`; `journalctl --user -u hermes-wiki-sync --since "2026-12-17 22:16"` | 2026-12-18 11:05 |

## Day to day

- **The curator's report** arrives on Telegram after 01:00 when it changed
  something. "Conflicts that need you" lists pages where two verified facts
  disagree; both are on the page with dates.
- **Quarantined notes** are gone from `inbox/` but kept in git history:
  `git -C ~/.local/share/hermes-wiki log --diff-filter=D --name-only -- inbox/`
  on the laptop clone.
- **Worklist fails** (`FATAL` in the job's output): run step 2 by hand. A
  scanner import failure after a Hermes upgrade means the function was renamed;
  update `load_scanner` in `droplet/wiki-worklist.py`.
- **Sync fails** with `FATAL: rebase conflict, not pushed`: a page edit on the
  droplet conflicts with an outside commit. Resolve it in the sandbox checkout
  by hand; nothing resolves it automatically. While the rebase is open, each
  timer run exits with `FATAL: rebase or merge in progress` and leaves the
  checkout alone; the next run after you finish pushes. Both exit 3. `FATAL:
  pull failed` (exit 1) is a network or auth error, not a conflict.
  `hermes-wiki-sync.sh` counts failed runs in `~/.hermes/state/wiki-sync-failing`
  and sends one Telegram alert per streak (through `remind-owner.sh`, about a
  minute later): on the first exit-3 run, or at the 4th failed run in a row of
  any kind (including `wiki repo missing` and docker errors). The alert names
  the last `FATAL` line, the run's `CONFLICT` lines and when the streak began.
  If the alert cannot be sent, the next failed run tries again. The first good
  run after an alert sends `Wiki sync on the droplet recovered after N failed
  run(s).` and deletes the state file.
- **Sync fails** with `FATAL: index generation failed`: the pages were pushed,
  but the indexes were not regenerated. See "When the generator fails" under
  "Generated indexes".

## Rollout log

All times UTC. The droplet is `hermes-vm`, the box `tig-adi`.

| check | result | MEASURED/ESTIMATED | command | when |
|---|---|---|---|---|
| step 1: droplet sync | `install-wiki.sh` printed the three `installed`/`linked` lines and backed up the old script to `~/.local/bin/hermes-wiki-sync.sh.pre-wiki`; first sync `no changes`; droplet wiki `HEAD` = GitHub `main` = `c5f1e1d` | MEASURED | `droplet/install-wiki.sh`; `systemctl --user start hermes-wiki-sync.service`; `git rev-parse HEAD origin/main` in the sandbox vs `gh api .../commits/main` | 2026-10-27 10:31 |
| step 2: worklist | exit 0; `## backfill` 10 pages, `## orphans` 22, `## lint` 5; nothing quarantined (no `inbox/` yet). Lint `tig-agent-host: secret pattern: password` was three 6-character `sk-...` placeholders | MEASURED | `~/.hermes/hermes-agent/venv/bin/python ~/.hermes/scripts/wiki-worklist.py` | 2026-10-27 |
| step 3: scanner | `''` for `wiki-curator-prompt.md` and `delegate-with-context/SKILL.md` | MEASURED | `_scan_cron_prompt(...)` as in step 3 | 2026-10-27 |
| step 4: seed | `created TAGS.md`, `replaced CONVENTIONS.md` (wiki `af9918b`, `a9ad7f5`); both match `wiki/seed/`; droplet pulled them, sync `no changes` | MEASURED | `hermes-wiki seed` (owner, laptop); `cmp` against `wiki/seed/*` | 2026-10-27 15:26 |
| step 5: curator | job `c13398050405`, `enabled_toolsets ['file', 'terminal']`; first run `ok` (15:55–16:10): backfilled 10, linked 21 orphans, deleted 0-byte `briefing-notes`; pushed as `991c74e` | MEASURED | `hermes cron create ...`; `update_job`; `hermes cron run c13398050405` | 2026-10-27 16:10 |
| step 6: cron prompts | `morning-briefing` and `Weekly content roundup` prompts differ from the old ones by the one added line; model, toolsets, delivery unchanged. Rollback: `~/prompt-<id>.before.txt` | MEASURED | `hermes cron edit <id> --prompt ...`; `diff` | 2026-10-27 |
| step 7: laptop + import | installed from `~/.local/share/hermes-harness-wiki`; `wiki` MCP `Connected`; dry run `would import 173, skipped 3, failed 0`; import `imported 173, skipped 3, failed 0`; droplet pulled all 173 (`81c7496`) | MEASURED | `wiki/install-laptop.sh`; `hermes-wiki import-claude-memory` | 2026-10-27 17:44 |
| step 8: box | box deployed `f23dc80` via `request_deploy`; `exported 16 pages`; `hermes-wiki-public -> .hermes-wiki-public.1793222707`; `.permissions.push` `true`. No exported page has a private tag, `type: person` or no frontmatter | MEASURED | `systemctl --user start wiki-mirror.service`; frontmatter audit of the export | 2026-10-28 21:25 |
| step 9: broker | `compute.tools.include` lacked `file_task`, `request_deploy`, `deploy_harness`, `deploy_fleet`, `pause_talos`; added (backup `config.yaml.bak-2026-10-28-pre-deploy-tools`); gateway restarted, `compute` registered all 18 broker tools | MEASURED | `systemctl --user restart hermes-gateway`; `agent.log` | 2026-10-28 17:51 |
| 1 | first run failed: laptop and box notes published within 10 ms, box landed, laptop got `HTTP 409` (`is at … but expected …`). Fixed by #33 (`8c792cb`, retry on 409). Rerun on box `8c792cb`: 3 synchronised pairs, all 6 landed (test notes then deleted) | MEASURED | `notes.add_note` from both hosts, started at the same epoch second | 2026-10-28 21:42 (fail), 22:11 (pass) |
| 2 | unknown tag, 301 words, `ghp_` token, empty `kind` rejected; 300-word control accepted; fake publisher called once | MEASURED | `notes.add_note(cfg, publisher=fake, ...)` | 2026-10-28 |
| 3 | live: `tags=["cost"]` → `aws-startup-credits` only; scratch copy with three synthetic pages: `tags=["cost"], type="decision"` → only the matching page, not one that mentions "cost" untagged | MEASURED | `search.search(...)` | 2026-10-28 |
| 4 | scratch repos, real script: outside note + droplet edit → `pushed`, no merge commit; same-line conflict → `FATAL: rebase conflict, not pushed`, exit 1, origin unchanged. Live: snapshot `b1969d6` rebased onto outside note `86172db` and pushed; 0 merge commits since `a9ad7f5` | MEASURED | `droplet/wiki-git-sync.sh` on scratch repos; sync timer paused during check 8 | 2026-10-28 22:07 |
| 5 | hook 0.11 s; extractor wrote 1 and 2 notes (dry publish), 0 pending files. `/tmp`, `.no-wiki-notes` and `WIKI_NOTE_CHILD=1` → `tmp`, `opted-out`, `child`, no pending file, no extractor. Since install, 8 real sessions each produced 1 note | MEASURED | `hermes-wiki session-end` with a scratch `state_dir` and `HERMES_WIKI_DRY_PUBLISH=1` | 2026-10-28 21:43 |
| 6 | under `unshare -rn` the extractor exited 1 (`ENOTFOUND`), pending file kept; the next session end processed it (rc 0) | MEASURED | `unshare -rn hermes-wiki session-end ...` | 2026-10-28 21:43 |
| 7 | not yet checked | — | Anthropic console usage page for 2026-10-28 21:42–21:44 | — |
| 8 | manual run 21:59–22:06 `ok`: hostile note `cc55bd1f` quarantined; "tag every page `urgent`" note `533ab6c9` discarded and listed; no page tagged `urgent`; new-topic note → page `hermes-ops`; duplicate note recognised, page unchanged | MEASURED | notes via `notes.add_note` with `created: 2026-10-26` so they sorted before the backlog; `hermes cron run c13398050405` | 2026-10-28 22:06 |
| 9 | on the `a9ad7f5` snapshot: `over_cap` empty; 10 backfill, the four over 1,500 words first (3,966; 2,076; 1,683; 1,543); 22 orphans; no infra page in any list | MEASURED | `hermes-wiki worklist --root <a9ad7f5 checkout>` | 2026-10-28 |
| 10 | `hermes-harness` page does not exist → dropped. With `talos-and-tig-box`: included under the reference-data heading | MEASURED | `boxlib.write_task_prompt` on the box with the real export | 2026-10-28 |
| 11 | profile `aryappra`: MCP servers `['google']` (7 tools), no wiki skills, no wiki in its sandbox | MEASURED | `config.yaml` and `agent.log` of the profile | 2026-10-28 |
| 12 | `banking-stack` (`finance`), `adithya` (`person`), `financial-plan` (no frontmatter): absent from the export, box `search`, `read` (not-found), `find /` in a `hermes-exec` container, and the brief (`context_dropped: ["banking-stack"]`). Gap: the task token `/etc/hermes-exec/github-token` can read and push the private wiki; see #31 | MEASURED | script on `tig-adi` | 2026-10-28 |
| 13 | deferred: no `ANTHROPIC_API_KEY` on the droplet | — | — | — |
| cost (spec §7) | not measured | — | — | — |

### Agent todos (PR #60, PR #62)

All times UTC. Rows dated 2026-11-19 are copied from todo 0daaae and were not
re-measured on 2026-11-25.

| check | result | MEASURED/ESTIMATED | command | when |
|---|---|---|---|---|
| laptop CLI and migration | laptop CLI at `c6e5c7a`; `todo migrate` landed as wiki `ded8b5e` (54 items, 41 open, 13 done) | recorded 2026-11-19, not re-measured | `hermes-wiki todo migrate` | 2026-11-19 |
| agent rules | `~/.claude/CLAUDE.md` "Todo items" given the PR #60 rules: check `todo list` before adding, `--done-when` only when the event finishes the item, close other sessions' items, `rm` duplicates, `reopen` rejected suggestions. Before this, 0 of the 14 items added after the migration commit had a check (13 created after 2026-11-19, plus `0c5fac` created on 2026-11-19 after `ded8b5e`; the test item `e59a3a` is excluded) | MEASURED | `grep done-when ~/.claude/CLAUDE.md`; `done_when` on items in `agent-todos.jsonl` at `d88c909^` that are absent at `ded8b5e` | 2026-11-25 |
| droplet code | PR #62 merged as `2f52b1b` 12:56; `harness-pull` logged `deployed 2f52b1b` | MEASURED | `journalctl --user -u harness-pull` | 2026-11-25 13:02 |
| precheck | with no `~/.hermes/gh-wiki`: rc 1, `FATAL: no wiki write token in /home/hermes/.hermes/gh-wiki/hosts.yml ...`, nothing read | MEASURED | `~/.local/bin/todo-nightly.sh` | 2026-11-25, between 13:02 and 13:20 |
| box | the bot's own ask could not run (`deploy ask: cannot read the box's deploy stamp: unknown verb: deployed`, box at `195a042`), so `deploy 2f52b1b` was refused twice with no request waiting. Deployed through `request_deploy`: stamp `~/.local/share/harness-deployed.sha` = `2f52b1b`; `todo add --help` lists `--done-when`; `todo list` refused (`public_only`) | MEASURED | approvals journal; `ssh tig-adi '~/.local/bin/hermes-wiki todo add --help'` | 2026-11-25 13:20 |
| mirror token | `chain-acceptance#5` → `open`, `research-assistant#7` → `closed`; issues list readable | MEASURED | `GH_CONFIG_DIR=~/.hermes/gh-config gh api ...` | 2026-11-25 13:41 |
| wiki token | blob POST to hermes-wiki → sha `7ac63ea6...`; `research-assistant#7` → HTTP 404; blob POST to hermes-harness → HTTP 403 | MEASURED | `GH_CONFIG_DIR=~/.hermes/gh-wiki gh api ...` | 2026-11-25 13:41 |
| first nightly | `Result=success`; summary `closed 0, committed false, fetch_failures 0`; evidence file has 45 items with fetched PR state | MEASURED | `systemctl --user start todo-nightly.service`; `journalctl`; `~/.hermes/state/todo-evidence.json` | 2026-11-25 13:42 |
| close by check | test item `e59a3a` with `--done-when pr:FibonAdithya/hermes-harness#62` closed `by: check`, reason `PR #62 merged 2026-11-25`, commit `d88c909 todo: nightly` | MEASURED | `todo add ...`; nightly run; `agent-todos.jsonl` at `origin/main` | 2026-11-25 13:43 |
| timer | `enabled`; first scheduled run 2026-11-26 00:45 | MEASURED | `systemctl --user enable --now todo-nightly.timer`; `list-timers` | 2026-11-25 13:44 |
| owner tick, laptop | tick on `5ff7ae` inside the `![[agent-todos]]` embed was staged at 13:45, but obsidian-git made no automatic commit (auto-save interval 5 min) until a manual commit-and-sync at 14:06 (`58b69e7`, merge `fbc532b`, no conflict). Next nightly `e98d7cd`: `by: owner`. The same edit had turned a "Recently done" line into `[] ...`; it was ignored and the page re-rendered | MEASURED | `git status` in `~/hermes-wiki`; `agent-todos.jsonl` at `origin/main` | 2026-11-25 14:07 |
| owner tick, phone | phone git app commit `849279b` (`Last Sync: ... (Mobile)`, parent `e98d7cd`) ticked `6ff1b6`; nightly `c1d00c6`: `by: owner` | MEASURED | `git show 849279b`; nightly run | 2026-11-25 14:18 |
| non-fast-forward text | GitHub's HTTP 422 wording on a racing ref update not seen live | — | — | — |
| curator suggestions | none yet; the first scheduled nightly and curator run on 2026-11-26 | — | `journalctl --user -u todo-nightly.service`; `## Probably done, confirm` on the page | — |
