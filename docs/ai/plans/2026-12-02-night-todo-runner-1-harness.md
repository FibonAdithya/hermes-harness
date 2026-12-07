# Night todo runner, plan 1 of 2: todo `needs_owner` field and briefing PR digest

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let an agent mark a todo item as needing the owner (with the one question to answer), show those items first on the todo page, and make the morning briefing reproduce a PR digest file.

**Architecture:** One optional field on the existing `Record` dataclass in `wiki/hermes_wiki/todorecords.py`, written only when set, so records without it serialize byte-for-byte as today. `todo edit` gains two flags; `todopage.render` gains a group; the droplet briefing prompt gains one step.

**Tech Stack:** Python 3.11+ (wiki package), pytest via `uv run`, markdown prompt.

**Spec:** research-assistant `docs/ai/specs/2026-12-02-night-todo-runner-design.md` (branch `docs/night-todo-runner`, commit 5368500), §4 and §5. Plan 2 (research-assistant) depends on this plan being merged and deployed to every host first.

## Global Constraints

- Records without `needs_owner` must serialize exactly as before: `dumps()` output for an existing `agent-todos.jsonl` is unchanged byte-for-byte (spec §4: "deployed readers reject unknown fields").
- `needs_owner` shape: `{"question": str, "by": str, "at": "YYYY-MM-DD"}`, or `null`/absent (both mean unset). `question` 1–300 chars after `.strip()`; `by` non-empty string ≤ 40 chars; `at` an ISO date. These shape rules live in **one** function, `check_needs_owner(obj) -> list[str]` in `todorecords.py`, called by `_record` on load and by `cmd_edit` before writing. The secret scan and the one-line rule run only on the write path (`validate()`), never on load: a load rule that a later scanner update could fail would make the file unreadable.
- **No write may produce a file that does not load.** `transact` runs `loads(new_jsonl)` before `store.commit` and raises `TodoError("refusing to write agent-todos.jsonl that does not load: ...")` if it fails. Reason: `loads` fails the whole file on one bad line, so any mismatch between a write path and `_record` (e.g. `by = cfg.source`, which `config.py` never length-checks) would break every todo command on every host until the file is repaired by hand.
- `needs_owner` is accepted on a record of any status when loading (never a load error), and `dumps()` writes it for `open` and `suggested` items and drops it for `done` items. Items are closed in several places that do not go through `cmd_done` (owner ticks in `todostore.py:43,66,76`, the nightly's check close, `todomigrate.py:162`), so a status-dependent *validation* rule would make the whole file unreadable after the owner ticks a flagged item. Dropping the key on dump covers every closing path in one place. It is kept on `suggested` items because a suggestion can be rejected (`cmd_reopen`) or expire (`todonightly.py:305`), returning the item to `open`; had the flag been dropped, plan 2's `apply_triage` would read its absence as "the owner answered" and re-triage an unanswered item.
- In memory, a record closed during a transaction still carries `needs_owner` until the next load (`transact` renders the page from the in-memory records). Every reader of the field other than `dumps` must therefore also check `status` (the page's Needs you group: `status == "open"` only).
- Briefing reads `/root/hermes-wiki/pr-digest.md`; reproduces, does not re-rate (model is v4.1-flash).
- Branch `feat/todo-needs-owner` from `origin/master` (worktree `.worktrees/todo-needs-owner`). Never merge or deploy from the plan; deploy is an owner-approved `deploy <sha>`.

## Review Focus

1. **First write by the new CLI on an old file** — must not add `"needs_owner": null` to any line (old readers on the droplet/box would fail the whole file). Test in Task 1.
2. **Nightly round-trip** — `todo nightly` loads and re-dumps every record; a set `needs_owner` must survive it unchanged. Test in Task 3.
3. **Closing or reopening a flagged item, by any path** — `cmd_done`, an owner tick imported by `todostore`, or the nightly's check close: the written line has no `needs_owner`, the file still loads, and the page rendered in the same transaction does not list it under Needs you; `reopen` does not bring it back. A curator suggestion on a flagged item keeps the flag, and rejecting the suggestion puts the item back under Needs you. Tests in Tasks 1–3.
4. **Question carrying a secret or a newline** — rejected by the existing `validate()` path, not written. Test in Task 2.
5. **Old CLI reading a file the new CLI wrote with a flag set** — still fails (known); the rollout order in plan 2 Task 12 prevents it. No test here; stated so the reviewer does not expect one.
6. **A write that would not load** — refused by `transact` before commit. Test in Task 1.

---

### Task 1: `needs_owner` on `Record`, validated, omitted when unset

**Files:**
- Modify: `wiki/hermes_wiki/todorecords.py` (`Record`, `_record`, `dumps`, new `check_needs_owner`, new `record_dict`), `wiki/hermes_wiki/todostore.py` (`transact`: load check before commit), `wiki/hermes_wiki/cli.py` (`todo show --json` and `todo list --json`, both `json.dumps(asdict(r), ...)` today, use `record_dict`)
- Test: `wiki/tests/test_todorecords.py`, `wiki/tests/test_todostore.py`, `wiki/tests/test_cli_todo.py`

**Interfaces:**
- Produces: `Record.needs_owner: dict | None = None`; `NEEDS_OWNER_Q_MAX = 300`; `NEEDS_OWNER_BY_MAX = 40`; `check_needs_owner(obj) -> list[str]` (error strings, each starting `needs_owner`; `[]` when valid; `None` is valid); `record_dict(r) -> dict` = `asdict(r)` minus `needs_owner` when it is `None` or `r.status == "done"`; `dumps()` uses `record_dict`.

- [ ] **Step 0: Create the fixture from master's code, before touching `todorecords.py`.** Build 3 records with the test file's `rec()` helper (one open with a `pr` check, one `suggested` with `suggestion`, one `done` with `closed`), write `tr.dumps(...)` to `wiki/tests/fixtures/agent-todos-sample.jsonl`. A hand-typed file would not match `dumps` key order and the test would fail for the wrong reason. Do not copy the real `agent-todos.jsonl`.

- [ ] **Step 1: Write the failing tests** (in `test_todorecords.py`, which imports `todorecords as tr` and has `rec()`; add `import json`, `from pathlib import Path`, `FIXTURES = Path(__file__).parent / "fixtures"`, `GOOD = {"question": "Which seed?", "by": "ra-night", "at": "2026-12-02"}`, `BASE = dict(id="abc123", title="t", details=[], project="p", created="2026-12-01", source="s")`)

```python
def test_dumps_omits_unset_needs_owner():
    assert "needs_owner" not in tr.dumps([rec("abc123")])
    # catches: dumps writing "needs_owner": null (Review Focus 1)

def test_existing_file_round_trips_byte_for_byte():
    text = (FIXTURES / "agent-todos-sample.jsonl").read_text()
    assert tr.dumps(tr.loads(text)) == text
    # catches: any change to key order, escaping, or an added key on old records

def test_needs_owner_round_trips():
    [r] = tr.loads(json.dumps({**BASE, "needs_owner": GOOD}) + "\n")
    assert r.needs_owner == GOOD
    assert json.loads(tr.dumps([r]))["needs_owner"] == GOOD
    # catches: field not loaded, or dropped on dump for open items

def test_null_needs_owner_loads_as_unset():
    [r] = tr.loads(json.dumps({**BASE, "needs_owner": None}) + "\n")
    assert r.needs_owner is None and "needs_owner" not in tr.dumps([r])
    # catches: null rejected as "not an object"

def test_question_300_chars_loads():
    [r] = tr.loads(json.dumps({**BASE, "needs_owner": {**GOOD, "question": "q" * 300}}) + "\n")
    assert len(r.needs_owner["question"]) == 300
    # catches: `>= 300` instead of `> 300` at load

@pytest.mark.parametrize("bad", [
    "x", {"question": "", "by": "a", "at": "2026-12-02"}, {"question": "   ", "by": "a", "at": "2026-12-02"},
    {"question": "q" * 301, "by": "a", "at": "2026-12-02"}, {"question": 5, "by": "a", "at": "2026-12-02"},
    {"question": "q", "by": "", "at": "2026-12-02"}, {"question": "q", "by": "b" * 41, "at": "2026-12-02"},
    {"question": "q", "by": "a", "at": "12/02"}, {"question": "q", "by": "a"},
    {"question": "q", "by": "a", "at": "2026-12-02", "extra": 1}])
def test_bad_needs_owner_rejected(bad):
    with pytest.raises(TodoError, match="needs_owner"):
        tr.loads(json.dumps({**BASE, "needs_owner": bad}) + "\n")
    # each case catches deleting one shape rule

def test_needs_owner_dropped_on_done_kept_on_suggested():
    done = {**BASE, "status": "done", "closed": {"at": "2026-12-02", "by": "agent"}, "needs_owner": GOOD}
    sugg = {**BASE, "id": "abc124", "status": "suggested", "suggestion": {"at": "2026-12-02"}, "needs_owner": GOOD}
    out = tr.dumps(tr.loads(json.dumps(done) + "\n" + json.dumps(sugg) + "\n")).splitlines()
    assert "needs_owner" not in json.loads(out[0])
    assert json.loads(out[1])["needs_owner"] == GOOD
    # catches: the drop rule being `status != "open"` (loses the flag on suggestion) or absent
```

In `test_todostore.py`: `test_transact_refuses_write_that_does_not_load` — a `Change` whose `fn` sets `records[0].needs_owner = {"question": "", "by": "x", "at": "2026-12-02"}` raises `TodoError` matching `does not load`, and the fake store's `commit` was never called. Catches: deleting the load check in `transact`.

In `test_cli_todo.py`: `test_show_and_list_json_omit_unset_needs_owner` — `todo show <id> --json` and `todo list --json` output for an unflagged record has no `needs_owner` key. Catches: cli still using `asdict`.

- [ ] **Step 2: Run** `cd wiki && uv run pytest tests/test_todorecords.py tests/test_todostore.py tests/test_cli_todo.py -v` — expect the new tests to FAIL (`unknown field needs_owner` / key present / commit called).
- [ ] **Step 3: Implement.** Add the field last in `Record`. Write `check_needs_owner` (300 and 40 are inclusive; question counted after `.strip()`; `at` must match `[0-9]{4}-[0-9]{2}-[0-9]{2}` and parse). `_record` raises `bad(errors[0])` when it returns errors. `record_dict` as in Interfaces; `dumps` and both `--json` paths in `cli.py` use it. In `transact`, after `new_jsonl = dumps(records)`, call `loads(new_jsonl)` and convert a `TodoError` into the refusal above.
- [ ] **Step 4: Run** the whole wiki suite `cd wiki && uv run pytest` — all pass.
- [ ] **Step 5: Commit** `git add wiki/hermes_wiki/todorecords.py wiki/hermes_wiki/todostore.py wiki/hermes_wiki/cli.py wiki/tests/test_todorecords.py wiki/tests/test_todostore.py wiki/tests/test_cli_todo.py wiki/tests/fixtures/agent-todos-sample.jsonl && git commit -m "todo: optional needs_owner field, omitted when unset"`

### Task 2: `todo edit --needs-owner / --clear-needs-owner`, `done` clears it, `show`/`list --json` print it

**Files:**
- Modify: `wiki/hermes_wiki/todocmds.py` (`cmd_edit`, `cmd_done`, `format_record`, `cmd_list` json), `wiki/hermes_wiki/cli.py` (edit parser at ~line 283 and dispatch at ~line 211)
- Test: `wiki/tests/test_todo_commands.py`, `wiki/tests/test_cli_todo.py`

**Interfaces:**
- Consumes: `Record.needs_owner` (Task 1).
- Produces: `cmd_edit(..., needs_owner: str | None = None, clear_needs_owner: bool = False, ...)`; CLI flags `--needs-owner TEXT`, `--clear-needs-owner` (mutually exclusive). `by` = `cfg.source` (the same value `todo add` writes as `source`); `at` = `today.isoformat()`. Setting is refused unless the item is `open` (a `suggested` item would keep the flag but not show it under Needs you; a `done` item would drop it on write). Clearing is allowed on any status.

- [ ] **Step 1: Write the failing tests** (use the existing fake tree fixtures in these files)
  - `test_edit_sets_needs_owner`: after `cmd_edit(..., needs_owner="Which seed?")` the stored record has `{"question": "Which seed?", "by": <cfg.source>, "at": "<today>"}`.
  - `test_edit_clear_needs_owner`: set then clear → key absent from the written jsonl line.
  - `test_needs_owner_refused_unless_open`: parametrized over a `done` and a `suggested` item — `cmd_edit` with `needs_owner=` raises `TodoError`, nothing written (a command-level refusal, not a load rule). Catches: the guard checking only `done`.
  - `test_needs_owner_secret_rejected`: question `"token ghp_" + "a"*36` → `TodoRejected` whose error starts `needs_owner`, nothing written. Catches: question not passed through `validate()`.
  - `test_needs_owner_newline_rejected`: `"a\nb"` → rejected (same rule `validate()` applies to detail lines).
  - `test_needs_owner_empty_rejected`: `"   "` → rejected, nothing written. Catches: an empty question reaching the store (which `transact`'s load check would also stop, with a worse message).
  - `test_needs_owner_301_chars_rejected` and `test_needs_owner_300_chars_accepted` (boundary).
  - `test_needs_owner_long_source_refused`: `cfg.source = "s" * 41` → `TodoRejected` from `check_needs_owner`, nothing written. Catches: `cmd_edit` not calling `check_needs_owner`.
  - `test_done_clears_needs_owner` and `test_reopen_does_not_restore_needs_owner`. Both are fully explained by the Task 1 dump rule; they guard against a later change that keeps the flag on closed items, and catch no mutation in `cmd_done` itself.
  - `test_show_prints_needs_owner`: `format_record` contains the line `needs owner: 2026-12-02 by ra-night: Which seed?`.
  - `test_cli_flags_mutually_exclusive`: `todo edit abc123 --needs-owner x --clear-needs-owner` exits 2.
- [ ] **Step 2: Run** `cd wiki && uv run pytest tests/test_todo_commands.py tests/test_cli_todo.py -v` — new tests FAIL.
- [ ] **Step 3: Implement.** Validate the question as a detail line: `validate(r.title, [question])` (todos.py: `MAX_DETAIL = 300` matches `NEEDS_OWNER_Q_MAX`, one line, no control characters, secret scan), and rewrite its `detail 1:` prefixes to `needs_owner:` so the refusal names the flag. Do not use the title path: `MAX_TITLE` is 120. Then build the object and run `check_needs_owner` on it; non-empty errors raise `TodoRejected`. `cmd_done` sets `r.needs_owner = None`. The `--json` paths already use `record_dict` (Task 1).
- [ ] **Step 4: Run** `cd wiki && uv run pytest` — all pass.
- [ ] **Step 5: Commit** the four files: `git commit -m "todo edit: --needs-owner / --clear-needs-owner; done clears it"`

### Task 3: "Needs you" group on the page; nightly preserves the field

**Files:**
- Modify: `wiki/hermes_wiki/todopage.py` (`render`)
- Test: `wiki/tests/test_todopage.py`, `wiki/tests/test_todonightly.py`, `wiki/tests/test_todostore.py`

**Interfaces:**
- Consumes: `Record.needs_owner`.
- Produces: page group heading exactly `## Needs you`, placed after "Probably done, confirm" and before the project groups. Members: records with `status == "open"` **and** `needs_owner` set (in-memory records can carry the flag on a just-closed item; see Global Constraints). Each item: the normal `_item` line plus lead `Needs you: <question> (<by>, <at>). Answer: ask an agent to run todo edit <id> --add-detail "<answer>" --clear-needs-owner`. Flagged items are not repeated under their project, and project groups are built from unflagged open items only, so a project whose open items are all flagged gets no heading.
- Produces (spec §4 "PR open" marker): an open item with at least one `pr` check in `done_when` shows `PR <repo>#<n>` (first such check) inside its parenthesis before the id: `- [ ] title (2026-12-01, PR owner/repo#7, id abc123)`. The marker sits inside the parenthesis so `_TICK` (`.* id ([0-9a-f]{6})\)$`) still matches. Applies in project groups and in Needs you; not in Probably done or Recently done.

- [ ] **Step 1: Write the failing tests**
  - `test_needs_you_group_first_after_suggestions`: records = one suggested, one open flagged (project `a`), one open unflagged (project `a`) → headings in order `## Probably done, confirm`, `## Needs you`, `## a`; the flagged id appears exactly once in the page.
  - `test_needs_you_lead_text`: the lead line equals the exact string above for question `Which seed?`, by `ra-night`, at `2026-12-02`, id `abc123`.
  - `test_no_needs_you_heading_when_none_flagged`: heading absent.
  - `test_page_unchanged_without_flags`: `render(records_without_flags, today)` equals the output of `render` at `origin/master` for the same fixture (store the expected page as a fixture file generated once with `origin/master`'s `todopage.py`, e.g. from a throwaway checkout, with a fixed `today`). The fixture records have no `pr` checks on open items, since the PR marker changes those lines on purpose. Catches: any change to unflagged rendering.
  - `test_done_item_with_in_memory_flag_not_in_needs_you`: a `done` record (closed today) with `needs_owner` set passed straight to `render` → no `## Needs you` heading; the id appears once, under `## Recently done`. Catches: filtering Needs you on `needs_owner` alone.
  - `test_no_empty_project_heading`: the only open item in project `a` is flagged → no `## a` heading. Catches: project list computed from all open items.
  - `test_suggested_flagged_item_only_under_probably_done`: a `suggested` record with `needs_owner` → appears under `## Probably done, confirm` only.
  - `test_pr_marker`: open item with `done_when=[{"pr": "o/r#7", "state": "merged"}]` renders `(2026-12-01, PR o/r#7, id abc123)`; ticking that line on the rendered page is read by `owner_actions` as a close. Catches: the marker placed after the id (tick regex no longer matches) or missing.
  - `test_nightly_preserves_needs_owner` (test_todonightly.py): run `nightly()` with the existing fakes on a store holding one flagged open item with no checks → written jsonl line still has the identical `needs_owner` object.
  - `test_nightly_check_close_drops_needs_owner`: a flagged item whose `pr:` check reports merged → closed, its line has no `needs_owner`, and `loads()` of the written file succeeds.
  - `test_owner_tick_on_flagged_item` (test_todostore.py): tick the flagged item's box on the page → imported as done, line has no `needs_owner`, file loads, and the page committed in the same transaction has no `## Needs you` heading. Catches: the dump rule missing, and the render filter missing.
  - `test_nightly_suggestion_keeps_needs_owner` (test_todonightly.py): a curator suggestion accepted for a flagged item → line has `status: suggested` and the identical `needs_owner`; then `cmd_reopen` on it → open, flag present, listed under `## Needs you`. Catches: the drop rule being `status != "open"`.
- [ ] **Step 2: Run** the two test files — new tests FAIL.
- [ ] **Step 3: Implement** in `render` and `_item`. Ticks: a flagged item's checkbox imports like any other (ticking closes it, and the Task 1 dump rule drops the flag).
- [ ] **Step 4: Run** `cd wiki && uv run pytest` — all pass.
- [ ] **Step 5: Commit** `git commit -m "todo page: Needs you group and PR marker"` (the source file, the three test files, plus the fixture page).

### Task 4: Morning briefing reproduces `pr-digest.md`

**Files:**
- Modify: `droplet/prompts/morning-briefing.md`, `runbooks/email-jobs.md` (the job table and the `hermes cron edit` line stay; add a sentence that the prompt now reads `pr-digest.md`)
- Test: `wiki/tests/test_briefing_prompt.py` (new; wiki tests already read droplet files, e.g. `test_sync.py`, `test_todo_nightly_sh.py`, and run in the `wiki` CI job)

**Interfaces:**
- Consumes: `/root/hermes-wiki/pr-digest.md`, written by plan 2 Task 10. Its first body line is `Night runner: N items worked, M PRs opened, K need you` and its frontmatter has `updated: YYYY-MM-DD`.

- [ ] **Step 1: Write the failing test** `test_briefing_reads_pr_digest`: the prompt text contains `/root/hermes-wiki/pr-digest.md`, the heading text `OPEN PRS`, the words `reproduce` and `do not re-rate`, and the stale rule `updated` + `not today`. (Guards removal of the step; the prompt is model input, so its behaviour is checked in Step 4.)
- [ ] **Step 2: Run** it — FAIL.
- [ ] **Step 3: Add step `0b) OPEN PRS`** after step 0: read the file; if missing, say "PR digest missing" in one line; if its `updated:` date is not today, say "PR digest is stale (from <date>)" and still show it; reproduce the night-runner line, then a table `Repo#N | What it does | Criticality | Age`, rows in file order; do not re-rate or reword criticality.
- [ ] **Step 4: Manual check (owner-attended, after deploy):** the cron job stores its own copy of the prompt, so deploying the file changes nothing until `hermes cron edit 3bc4e11d29b1 --script already-read-3bc4e11d29b1.py --prompt "$(cat droplet/prompts/morning-briefing.md)"` is run on the droplet (runbooks/email-jobs.md:57; keep the `.before.txt` backup step). Then run the job once with `hermes cron run 3bc4e11d29b1` against a hand-written `pr-digest.md` and paste the PR section of the output into the PR thread. Not part of CI.
- [ ] **Step 5: Commit** `git commit -m "briefing: reproduce the night runner's PR digest"`

### Task 5: Open the PR (do not merge)

- [ ] `cd wiki && uv run pytest` and the droplet tests pass; `git status --short` shows only the files above.
- [ ] Push `feat/todo-needs-owner` (probe SSH first per CLAUDE.md; fall back to `https-origin`), open a PR whose body says it must be deployed to laptop, droplet, box and tig-adi before plan 2's runner sets `store_writes = true`. Stop at green CI.
