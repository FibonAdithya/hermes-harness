# One-line agent todo page and `todo show` (step A) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `agent-todos.md` shows one line per item with no detail lines, and
`hermes-wiki todo show ID` prints one item in full.

**Architecture:** `todopage._item` stops emitting detail lines and the page gains one visible
hint line. A new `todocmds.cmd_show` reads `agent-todos.jsonl` from the tree (read-only, no
transaction), `todocmds.format_record` turns a record into text, and `cli.py` wires a `show`
subcommand. No schema change.

**Tech Stack:** Python 3, argparse, pytest, uv. Tests run from `wiki/`.

**Spec:** `docs/ai/specs/2026-11-30-todo-summaries-design.md`, sections "Design, step A" and
"Tests" (step A). Step B is out of scope for this plan.

## Global Constraints

- No change to `Record`, the JSONL codec, or `_TICK`.
- The lead line under "Probably done, confirm" (`Looks done: ...`) and "Recently done"
  (`Closed ...`) stays.
- `todo show` on a `public_only` wiki exits 2 before any GitHub call, like `todo list`.
- `todo show` with an unknown id exits 1 with `no item with id ID`.
- Hint line text, exactly: ``Details of an item: `hermes-wiki todo show ID` ``
- Test command (from `wiki/`): `uv run --extra dev python -m pytest -q`. Baseline MEASURED
  2026-11-30 at d81de04: `834 passed`.

## Review Focus

1. **Older client writes after merge.** The page comes back with detail lines, and some of
   them look like items (`  - - [x] ... id 222222)`). `owner_actions` must still read only the
   item lines. The existing detail-lookalike tests render with new code and so stop covering
   this. Task 1 adds a hand-written old-format page test.
2. **`show` on a suggested or done item.** The owner and partner need to see why it was
   suggested or closed. Task 2 tests that the suggestion reason and close reason are printed.
3. **`show` before migration** (no `agent-todos.jsonl`). This must exit 1 with
   `run hermes-wiki todo migrate first`, not fall back to `todos.md` and not crash. Task 2 tests it.
4. **`show` with a near-miss id** (`ABC123`, `abc12`). This must exit 1 as unknown. `_find`
   compares exactly, and Task 2's unknown-id test includes `ABC123`.
5. **Empty store.** The page renders the hint line and no headings, with no exception.
   Task 1 extends `test_render_empty_store`.

---

### Task 1: Page renders one line per item, plus the hint line

**Files:**
- Modify: `wiki/hermes_wiki/todopage.py` (`_item`, `render`, new constant `_HINT`)
- Test: `wiki/tests/test_todopage.py`
- Modify: `runbooks/wiki.md` (page-format paragraph, the one that ends "with its details
  indented two spaces")

**Interfaces:**
- Consumes: nothing new.
- Produces: `render(records, today) -> str` with no detail lines. Signature unchanged.

- [ ] **Step 1: Update the existing format test and add the new ones**

In `test_ticks_roundtrip`, replace the line
`assert "- [ ] t (2026-11-10, id 111111)\n  - a detail\n" in page` with:

```python
    assert "- [ ] t (2026-11-10, id 111111)\n" in page
    assert "a detail" not in page
```

Add:

```python
def test_item_renders_one_line_without_details():
    page = render([rec("111111", details=["first d", "second d", "third d"])], TODAY)
    item_lines = [ln for ln in page.splitlines() if ln.startswith(("- [", "  - "))]
    assert item_lines == ["- [ ] t (2026-11-10, id 111111)"]
    assert not any(d in page for d in ("first d", "second d", "third d"))
    # catches details still printed (mutation: restore lines.extend(... r.details))


def test_lead_lines_kept_for_suggested_and_recent():
    sugg = rec("333333", status="suggested", details=["hidden"],
               suggestion={"at": "2026-11-18", "reason": "merged", "evidence": "pr"})
    page = render([sugg, done("222222", 1, details=["hidden"])], TODAY)
    assert "- [ ] t (alpha, 2026-11-10, id 333333)\n  - Looks done: merged (curator, 2026-11-18)\n" in page
    assert "- [x] t (alpha, 2026-11-10, id 222222)\n  - Closed " in page
    assert "hidden" not in page
    # catches the lead line dropped along with the details (mutation: delete the `if lead` branch)


def test_hint_line_visible_after_header():
    page = render([rec("111111")], TODAY)
    _, body = parse(page)
    assert "\nDetails of an item: `hermes-wiki todo show ID`\n" in "\n" + body
    assert not any(ln.startswith("<!--") and "todo show" in ln for ln in body.splitlines())
    # catches the hint missing or placed inside the hidden HTML comment


def test_owner_actions_on_old_format_page_with_detail_lines():
    page = ("## alpha\n- [x] a (2026-11-01, id 111111)\n  - a detail\n"
            "  - - [ ] fake (2026-11-01, id 222222)\n- [ ] b (2026-11-01, id 222222)\n"
            "## Recently done\n- [ ] c (alpha, 2026-11-01, id 333333)\n"
            "  - Closed 2026-11-01 by owner: ticked\n  - - [x] fake (2026-11-01, id 333333)\n")
    assert owner_actions(page) == ({"111111"}, {"333333"})
    # catches an unanchored regex reading an old client's detail lookalike as an item (Review Focus 1)
```

In `test_render_empty_store`, add
`assert "Details of an item: `hermes-wiki todo show ID`" in page` and
`assert headings(page) == []` (Review Focus 5).

- [ ] **Step 2: Run them and confirm they fail**

Run: `cd wiki && uv run --extra dev python -m pytest -q tests/test_todopage.py`
Expected: `test_item_renders_one_line_without_details`, `test_ticks_roundtrip`,
`test_lead_lines_kept_for_suggested_and_recent`, `test_hint_line_visible_after_header` and
`test_render_empty_store` FAIL. `test_owner_actions_on_old_format_page_with_detail_lines`
PASSES already: it pins current parsing behaviour against the render change.

- [ ] **Step 3: Implement in `wiki/hermes_wiki/todopage.py`**

- `_item(r, box, with_project, lead) -> list[str]`: drop the
  `lines.extend(f"  - {d}" for d in r.details)` line. Nothing else changes.
- Add `_HINT = "Details of an item: `hermes-wiki todo show ID`"`, and in `render` emit it on
  its own line after `{_NOTE}` in the string passed to `frontmatter.dump`.

- [ ] **Step 4: Run the full suite**

Run: `cd wiki && uv run --extra dev python -m pytest -q`
Expected: `838 passed` (834 + 4 new tests; the edited tests are not new).

- [ ] **Step 5: Mutation-check**

Re-add the `lines.extend(...)` line. Confirm `test_item_renders_one_line_without_details`,
`test_ticks_roundtrip` and `test_lead_lines_kept_for_suggested_and_recent` fail, then restore
it. Move `_HINT` inside the `_NOTE` comment string, confirm
`test_hint_line_visible_after_header` fails, then restore it. Change `_item`'s line to end
`id {r.id}]` instead of `id {r.id})`. Confirm
`tests/test_todostore.py::test_owner_tick_and_agent_change_land_together` fails (it ticks a
line from `render` and runs the import, which is the spec's "Ticks" test for step A), then
restore it.

- [ ] **Step 6: Update `runbooks/wiki.md`**

In the page-format paragraph, replace ", with its details indented two spaces" with: ". Items
in "Probably done, confirm" and "Recently done" have one indented line with the curator's or
the closer's reason. Details are not on the page; `hermes-wiki todo show ID` prints them. A
visible line under the header says so."

- [ ] **Step 7: Commit**

```bash
git add wiki/hermes_wiki/todopage.py wiki/tests/test_todopage.py runbooks/wiki.md
git commit -m "wiki: agent-todos.md shows one line per item, details via todo show"
```

---

### Task 2: `hermes-wiki todo show ID [--json]`

**Files:**
- Modify: `wiki/hermes_wiki/todocmds.py` (new `cmd_show`, `format_record`)
- Modify: `wiki/hermes_wiki/cli.py` (`_add_todo` parser, `_cmd_todo` dispatch)
- Test: `wiki/tests/test_todo_commands.py`, `wiki/tests/test_cli_todo.py`
- Modify: `runbooks/wiki.md` ("Commands" list, after the `todo list` entry)

**Interfaces:**
- Consumes: `todocmds._find(records, item_id) -> Record` (raises `TodoError(..., 1)`),
  `todorecords.loads`, `todostore.JSONL`, `todocmds.MIGRATE_FIRST`.
- Produces:
  - `cmd_show(cfg: WikiConfig, tree, item_id: str) -> Record`
  - `format_record(r: Record) -> str`

- [ ] **Step 1: Write the failing command tests in `test_todo_commands.py`**

```python
def test_show_returns_record_and_format_has_everything(tmp_path):
    r = Record(id="aaaaaa", title="Fix it", details=["d one", "d two"], project="chain",
               created="2026-11-10", source="claude-box",
               done_when=[{"pr": "a/b#3", "state": "merged"}])
    tree, _ = seed(tmp_path, [r, rec("bbbbbb")])
    got = todocmds.cmd_show(cfg_for(tmp_path), tree, "aaaaaa")
    assert got == r
    text = todocmds.format_record(got)
    for want in ("aaaaaa", "Fix it", "chain", "2026-11-10", "open", "d one", "d two", "pr:a/b#3"):
        assert want in text
    # catches a show that prints only the title, or returns the wrong record


def test_show_prints_suggestion_and_close_reasons(tmp_path):
    s = rec("aaaaaa", "suggested", suggestion={"at": "2026-11-18", "reason": "PR merged", "evidence": "e"})
    d = rec("bbbbbb", "done", closed={"at": "2026-11-17", "by": "agent", "reason": "shipped it"})
    assert "PR merged" in todocmds.format_record(s) and "2026-11-18" in todocmds.format_record(s)
    t = todocmds.format_record(d)
    assert "shipped it" in t and "agent" in t and "2026-11-17" in t
    # catches dropping suggestion/closed from the text (Review Focus 2)


def test_show_unknown_or_near_miss_id_exits_1(tmp_path):
    tree, _ = seed(tmp_path, [rec("abc123")])
    for bad in ("ffffff", "ABC123", "abc12"):
        with pytest.raises(TodoError, match=f"no item with id {bad}") as e:
            todocmds.cmd_show(cfg_for(tmp_path), tree, bad)
        assert e.value.code == 1
    # catches case-insensitive or prefix matching (Review Focus 4)


def test_show_refused_on_public_only_without_gh_call(tmp_path):
    class NoTree:
        def head(self):
            raise AssertionError("tree read on a public_only wiki")
    with pytest.raises(TodoError) as e:
        todocmds.cmd_show(cfg_for(tmp_path, public_only=True), NoTree(), "aaaaaa")
    assert e.value.code == 2
    # catches checking public_only after reading the tree (leaks private items to the box)


def test_show_unmigrated_exits_1(tmp_path):
    d = tmp_path / "dry"
    d.mkdir()
    (d / "todos.md").write_text("# Todos\n", encoding="utf-8")
    with pytest.raises(TodoError, match="todo migrate first") as e:
        todocmds.cmd_show(cfg_for(tmp_path), DryTree(d), "aaaaaa")
    assert e.value.code == 1
    # catches a KeyError/None crash or a silent fallback to todos.md (Review Focus 3)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `cd wiki && uv run --extra dev python -m pytest -q tests/test_todo_commands.py -k show`
Expected: 5 FAIL with `AttributeError: module 'hermes_wiki.todocmds' has no attribute 'cmd_show'`.

- [ ] **Step 3: Implement in `wiki/hermes_wiki/todocmds.py`**

- `cmd_show(cfg, tree, item_id) -> Record`, in this order: if `cfg.public_only`, raise
  `TodoError("todo show is not available on a public_only wiki", code=2)`; then
  `tree.head()`, turning `StoreError` into `TodoError(f"GitHub: {e}")` as `cmd_list` does; if
  `files.get(JSONL)` is `None`, raise `TodoError(MIGRATE_FIRST, 1)`; otherwise return
  `_find(loads(text), item_id)`.
- `format_record(r) -> str`: one `key: value` line each for id, title, project, created,
  source, status. Then a `details:` line followed by each detail as `  - TEXT`, then
  `checks:` followed by each check as `  - pr:OWNER/REPO#N` or `  - issue:OWNER/REPO#N`
  (from the dict's `pr` or `issue` key). Add `closed: AT by BY: REASON` when `r.closed` is
  set, and `suggestion: AT: REASON` when `r.suggestion` is set. Leave out the `details:` and
  `checks:` headers when the list is empty. End with a trailing newline.

- [ ] **Step 4: Write the failing CLI test in `test_cli_todo.py`**

```python
def test_show_text_json_unknown(env, migrated, capsys):
    conf = str(env.conf())
    assert cli.main(["todo", "add", "Show me", "--detail", "hidden detail", "--config", conf]) == 0
    i = capsys.readouterr().out.strip()
    assert cli.main(["todo", "show", i, "--config", conf]) == 0
    out = capsys.readouterr().out
    assert "Show me" in out and "hidden detail" in out
    assert cli.main(["todo", "show", i, "--json", "--config", conf]) == 0
    obj = json.loads(capsys.readouterr().out)
    assert obj["id"] == i and obj["details"] == ["hidden detail"]
    assert cli.main(["todo", "show", "ffffff", "--config", conf]) == 1
    assert "no item with id ffffff" in capsys.readouterr().err
    # catches the subcommand not wired, --json ignored, or the error code swallowed


def test_public_only_show_exit2_no_gh_call(env, monkeypatch, capsys):
    monkeypatch.delenv("HERMES_WIKI_DRY_PUBLISH", raising=False)
    assert cli.main(["todo", "show", "aaaaaa", "--config", str(env.conf(public_only=True))]) == 2
    assert not env.gh_log.exists()
    # catches the CLI reading GitHub before cmd_show's public_only check
```

- [ ] **Step 5: Run them and confirm they fail**

Run: `cd wiki && uv run --extra dev python -m pytest -q tests/test_cli_todo.py -k show`
Expected: 2 FAIL. Both raise `SystemExit: 2` from argparse (`invalid choice: 'show'`), because
`cli.main` calls `parse_args` without catching it.

- [ ] **Step 6: Wire the CLI in `wiki/hermes_wiki/cli.py`**

In `_add_todo`: `sh = tsub.add_parser("show", help="print one item in full")`, then
`sh.add_argument("id")` and `sh.add_argument("--json", action="store_true", help="the
record as one JSON object")`. In `_cmd_todo`, add an `elif args.todo_cmd == "show":` branch
before the final `else`. With `--json` it prints
`json.dumps(asdict(r), sort_keys=True, ensure_ascii=False)` (as `list --json` does), and
otherwise `todocmds.format_record(r)` with `end=""`.

- [ ] **Step 7: Run the full suite**

Run: `cd wiki && uv run --extra dev python -m pytest -q`
Expected: `845 passed` (838 + 5 + 2).

- [ ] **Step 8: Mutation-check**

Make each change below, confirm the named test fails, then restore:
- `format_record` skips details: `test_show_returns_record_and_format_has_everything`.
- The `public_only` check moved after `tree.head()`: `test_show_refused_on_public_only_without_gh_call`.
- `_find` swapped for a lowercase-prefix match: `test_show_unknown_or_near_miss_id_exits_1`.
- The CLI ignores `--json`: `test_show_text_json_unknown`.

- [ ] **Step 9: Update `runbooks/wiki.md`**

After the `todo list` entry in "Commands", add:
"- `hermes-wiki todo show ID [--json]` prints one item in full: fields, details, checks,
  and the close or suggestion reason. `--json` prints the record as one JSON object. Unknown
  id exits 1; refused (exit 2) on a `public_only` wiki."

- [ ] **Step 10: Commit**

```bash
git add wiki/hermes_wiki/todocmds.py wiki/hermes_wiki/cli.py wiki/tests/test_todo_commands.py wiki/tests/test_cli_todo.py runbooks/wiki.md
git commit -m "wiki: hermes-wiki todo show prints one item in full"
```

---

### Task 3: PR, merge, rollout (orchestrator only, not a subagent)

- [ ] **Step 1:** Run `git status --short` and confirm only the files from Tasks 1 and 2 plus this
  plan and the spec are staged. Push `docs/todo-summaries` after probing SSH (CLAUDE.md "Git remotes").
  Open the PR and check it exists with `gh pr list --head docs/todo-summaries --json number,state,url`.
- [ ] **Step 2:** `gh pr checks <n> --watch`, paste the raw output, and resolve review findings. The
  owner merges.
- [ ] **Step 3: Droplet.** `harness-pull` updates `~/hermes-harness`, and `todo-nightly.sh` runs
  with `PYTHONPATH=$HARNESS/wiki`, so no install step is needed. Verify on the droplet:
  `git -C ~/hermes-harness log -1 --oneline` shows the merge SHA, and
  `PYTHONPATH=~/hermes-harness/wiki python3 -m hermes_wiki todo show --help` exits 0.
- [ ] **Step 4: Laptop.** The install clone `~/.local/share/hermes-harness-wiki` was at 2a837ae
  on 2026-11-30. Run `git -C ~/.local/share/hermes-harness-wiki pull --ff-only` and then
  `~/.local/share/hermes-harness-wiki/wiki/install-laptop.sh`. Verify that
  `hermes-wiki todo show --help` exits 0.
- [ ] **Step 5: Box.** Deploy via the approvals flow (`deploy <sha>`; runbooks/dispatch.md). Verify
  on the box that `~/.local/bin/hermes-wiki todo show --help` exits 0.
- [ ] **Step 6: Page.** After the next write (or the next nightly at 00:45), open
  `~/hermes-wiki/agent-todos.md`. Count lines with `wc -l` and `grep -c '^  - '`. Expected:
  only lead lines under "Probably done" and "Recently done". Report the before (387) and after
  counts as MEASURED.
- [ ] **Step 7: Instructions.** Add one line under "Todo items" in `~/.claude/CLAUDE.md`:
  ``- `hermes-wiki todo show <id>` prints one item in full (the page shows titles only).``
  Do this only after Steps 3–5, so agents are not told about a command their machine lacks.
