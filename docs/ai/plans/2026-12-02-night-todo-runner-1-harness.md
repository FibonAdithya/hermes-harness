# Night todo runner, plan 1 of 2: todo `needs_owner` field and briefing PR digest

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let an agent mark a todo item as needing the owner (with the one question to answer), show those items first on the todo page, and make the morning briefing reproduce a PR digest file.

**Architecture:** One optional field on the existing `Record` dataclass in `wiki/hermes_wiki/todorecords.py`, written only when set, so records without it serialize byte-for-byte as today. `todo edit` gains two flags; `todopage.render` gains a group; the droplet briefing prompt gains one step.

**Tech Stack:** Python 3.11+ (wiki package), pytest via `uv run`, markdown prompt.

**Spec:** research-assistant `docs/ai/specs/2026-12-02-night-todo-runner-design.md` (branch `docs/night-todo-runner`, commit 5368500), §4 and §5. Plan 2 (research-assistant) depends on this plan being merged and deployed to every host first.

## Global Constraints

- Records without `needs_owner` must serialize exactly as before: `dumps()` output for an existing `agent-todos.jsonl` is unchanged byte-for-byte (spec §4: "deployed readers reject unknown fields").
- `needs_owner` shape: `{"question": str, "by": str, "at": "YYYY-MM-DD"}`. `question` 1–300 chars after `validate()` (secret scan); `by` non-empty string ≤ 40 chars.
- `needs_owner` is accepted on a record of any status when loading (never a load error), and `dumps()` writes it only for `open` items. Items are closed in several places that do not go through `cmd_done` (owner ticks in `todostore.py:43,66,76`, the nightly's check close, `todomigrate.py:162`), so an open-only *validation* rule would make the whole file unreadable after the owner ticks a flagged item. Dropping the key on dump covers every closing path in one place.
- Briefing reads `/root/hermes-wiki/pr-digest.md`; reproduces, does not re-rate (model is v4.1-flash).
- Branch `feat/todo-needs-owner` from `origin/master` (worktree `.worktrees/todo-needs-owner`). Never merge or deploy from the plan; deploy is an owner-approved `deploy <sha>`.

## Review Focus

1. **First write by the new CLI on an old file** — must not add `"needs_owner": null` to any line (old readers on the droplet/box would fail the whole file). Test in Task 1.
2. **Nightly round-trip** — `todo nightly` loads and re-dumps every record; a set `needs_owner` must survive it unchanged. Test in Task 3.
3. **Closing or reopening a flagged item, by any path** — `cmd_done`, an owner tick imported by `todostore`, or the nightly's check close: the written line has no `needs_owner` and the file still loads; `reopen` does not bring it back. Tests in Tasks 1–3.
4. **Question carrying a secret or a newline** — rejected by the existing `validate()` path, not written. Test in Task 2.
5. **Old CLI reading a file the new CLI wrote with a flag set** — still fails (known); the rollout order in plan 2 Task 12 prevents it. No test here; stated so the reviewer does not expect one.

---

### Task 1: `needs_owner` on `Record`, validated, omitted when unset

**Files:**
- Modify: `wiki/hermes_wiki/todorecords.py` (`Record`, `_record`, `dumps`)
- Test: `wiki/tests/test_todorecords.py`

**Interfaces:**
- Produces: `Record.needs_owner: dict | None = None`; `NEEDS_OWNER_Q_MAX = 300`; `dumps()` omits the key when `None`.

- [ ] **Step 1: Write the failing tests**

```python
def test_dumps_omits_unset_needs_owner():
    r = Record(id="abc123", title="t", details=[], project="p", created="2026-12-01", source="s")
    assert "needs_owner" not in dumps([r])

def test_existing_file_round_trips_byte_for_byte():
    text = (FIXTURES / "agent-todos-sample.jsonl").read_text()   # copy of 3 real-shaped lines, no needs_owner
    assert dumps(loads(text)) == text

def test_needs_owner_round_trips():
    line = {"id": "abc123", "title": "t", "details": [], "project": "p", "created": "2026-12-01",
            "source": "s", "needs_owner": {"question": "Which seed?", "by": "ra-night", "at": "2026-12-02"}}
    [r] = loads(json.dumps(line) + "\n")
    assert r.needs_owner == line["needs_owner"]
    assert json.loads(dumps([r]))["needs_owner"] == line["needs_owner"]

@pytest.mark.parametrize("bad", [
    "x", {"question": "", "by": "a", "at": "2026-12-02"}, {"question": "q" * 301, "by": "a", "at": "2026-12-02"},
    {"question": "q", "by": "", "at": "2026-12-02"}, {"question": "q", "by": "a", "at": "12/02"},
    {"question": "q", "by": "a", "at": "2026-12-02", "extra": 1}])
def test_bad_needs_owner_rejected(bad):
    with pytest.raises(TodoError, match="needs_owner"):
        loads(json.dumps({**BASE, "needs_owner": bad}) + "\n")

def test_needs_owner_on_done_item_loads_and_is_dropped_on_dump():
    [r] = loads(json.dumps({**BASE, "status": "done", "closed": {"at": "2026-12-02", "by": "agent"},
                            "needs_owner": GOOD}) + "\n")
    assert "needs_owner" not in dumps([r])
```

- [ ] **Step 2: Run** `cd wiki && uv run pytest tests/test_todorecords.py -v` — expect the new tests to FAIL (`unknown field needs_owner` / key present).
- [ ] **Step 3: Implement.** Add the field last in `Record`. In `_record`, validate the shape above (300 is inclusive; question length counted after `.strip()`). In `dumps`, build `asdict(r)` and `pop("needs_owner")` when it is `None` **or** `r.status != "open"`. Use the same helper for `todo list --json` (`cli.py:255` prints `json.dumps(asdict(r))` today).
- [ ] **Step 4: Run** the whole wiki suite `cd wiki && uv run pytest` — all pass.
- [ ] **Step 5: Commit** `git add wiki/hermes_wiki/todorecords.py wiki/tests/test_todorecords.py wiki/tests/fixtures/agent-todos-sample.jsonl && git commit -m "todo: optional needs_owner field, omitted when unset"`

### Task 2: `todo edit --needs-owner / --clear-needs-owner`, `done` clears it, `show`/`list --json` print it

**Files:**
- Modify: `wiki/hermes_wiki/todocmds.py` (`cmd_edit`, `cmd_done`, `format_record`, `cmd_list` json), `wiki/hermes_wiki/cli.py` (edit parser at ~line 283 and dispatch at ~line 211)
- Test: `wiki/tests/test_todo_commands.py`, `wiki/tests/test_cli_todo.py`

**Interfaces:**
- Consumes: `Record.needs_owner` (Task 1).
- Produces: `cmd_edit(..., needs_owner: str | None = None, clear_needs_owner: bool = False, ...)`; CLI flags `--needs-owner TEXT`, `--clear-needs-owner` (mutually exclusive). `by` = `cfg.source` (the same value `todo add` writes as `source`); `at` = `today.isoformat()`.

- [ ] **Step 1: Write the failing tests** (use the existing fake tree fixtures in these files)
  - `test_edit_sets_needs_owner`: after `cmd_edit(..., needs_owner="Which seed?")` the stored record has `{"question": "Which seed?", "by": <cfg.source>, "at": "<today>"}`.
  - `test_edit_clear_needs_owner`: set then clear → key absent from the written jsonl line.
  - `test_needs_owner_refused_on_done_item`: `cmd_edit` on a done item with `needs_owner=` raises `TodoError`, nothing written (a command-level refusal, not a load rule).
  - `test_needs_owner_secret_rejected`: question `"token ghp_" + "a"*36` → `TodoRejected`, nothing written.
  - `test_needs_owner_newline_rejected`: `"a\nb"` → rejected (same rule `validate()` applies to detail lines).
  - `test_needs_owner_301_chars_rejected` and `test_needs_owner_300_chars_accepted` (boundary).
  - `test_done_clears_needs_owner` and `test_reopen_does_not_restore_needs_owner`.
  - `test_show_prints_needs_owner`: `format_record` contains the line `needs owner: 2026-12-02 by ra-night: Which seed?`.
  - `test_cli_flags_mutually_exclusive`: `todo edit abc123 --needs-owner x --clear-needs-owner` exits 2.
- [ ] **Step 2: Run** `cd wiki && uv run pytest tests/test_todo_commands.py tests/test_cli_todo.py -v` — new tests FAIL.
- [ ] **Step 3: Implement.** Validate the question as a detail line: `validate(r.title, [question])` (todos.py: `MAX_DETAIL = 300` matches `NEEDS_OWNER_Q_MAX`, one line, no control characters, secret scan). Do not use the title path: `MAX_TITLE` is 120. `cmd_done` sets `r.needs_owner = None`. `cmd_list --json` already serializes records; make sure it uses the same omit-when-None rule.
- [ ] **Step 4: Run** `cd wiki && uv run pytest` — all pass.
- [ ] **Step 5: Commit** the four files: `git commit -m "todo edit: --needs-owner / --clear-needs-owner; done clears it"`

### Task 3: "Needs you" group on the page; nightly preserves the field

**Files:**
- Modify: `wiki/hermes_wiki/todopage.py` (`render`)
- Test: `wiki/tests/test_todopage.py`, `wiki/tests/test_todonightly.py`, `wiki/tests/test_todostore.py`

**Interfaces:**
- Consumes: `Record.needs_owner`.
- Produces: page group heading exactly `## Needs you`, placed after "Probably done, confirm" and before the project groups. Each item: the normal `_item` line plus lead `Needs you: <question> (<by>, <at>). Answer: ask an agent to run todo edit <id> --add-detail "<answer>" --clear-needs-owner`. Flagged items are not repeated under their project.

- [ ] **Step 1: Write the failing tests**
  - `test_needs_you_group_first_after_suggestions`: records = one suggested, one open flagged (project `a`), one open unflagged (project `a`) → headings in order `## Probably done, confirm`, `## Needs you`, `## a`; the flagged id appears exactly once in the page.
  - `test_needs_you_lead_text`: the lead line equals the exact string above for question `Which seed?`, by `ra-night`, at `2026-12-02`, id `abc123`.
  - `test_no_needs_you_heading_when_none_flagged`: heading absent.
  - `test_page_unchanged_without_flags`: `render(records_without_flags, today)` equals the output of `render` at `origin/master` for the same fixture (store the expected page as a fixture file generated once from master).
  - `test_nightly_preserves_needs_owner` (test_todonightly.py): run `nightly()` with the existing fakes on a store holding one flagged open item with no checks → written jsonl line still has the identical `needs_owner` object.
  - `test_nightly_check_close_drops_needs_owner`: a flagged item whose `pr:` check reports merged → closed, its line has no `needs_owner`, and `loads()` of the written file succeeds.
  - `test_owner_tick_on_flagged_item` (test_todostore.py): tick the flagged item's box on the page → imported as done, line has no `needs_owner`, file loads.
- [ ] **Step 2: Run** the two test files — new tests FAIL.
- [ ] **Step 3: Implement** in `render`. Ticks: a flagged item's checkbox imports like any other (ticking closes it, and Task 2's `done` rule clears the flag).
- [ ] **Step 4: Run** `cd wiki && uv run pytest` — all pass.
- [ ] **Step 5: Commit** `git commit -m "todo page: Needs you group"` (the source file, the three test files, plus the fixture page).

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
