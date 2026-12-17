# Generated wiki indexes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Generate the wiki's `index.md` and one subindex per tag from page frontmatter, so that no agent edits an index and a damaged one is rebuilt by the next sync.

**Architecture:** Every page gets a `summary` frontmatter key. A pure function in `hermes_wiki/indexes.py` turns pages and tag descriptions into `{path: text}`. The droplet's 15-minute sync runs it after its rebase, and the box export runs the same function on public pages only. A one-off `--migrate` moves today's summaries from `index.md` into the pages.

**Tech Stack:** Python 3.12 stdlib only (the code runs in `hermes-sandbox:latest`), bash, git, pytest.

**Spec:** `docs/ai/specs/2026-12-17-wiki-generated-index-design.md`

## Global Constraints

- Code in `wiki/hermes_wiki/` that the container runs uses the stdlib only. `box/boxlib.py` must not import `hermes_wiki`.
- Generated files are exactly `index.md` and `indexes/index-<tag>.md`. Any other file in `indexes/` is an ordinary page and is never deleted.
- `summary` is one line, always written in double quotes, plain text, at most 300 characters.
- A page without a summary is listed as `(no summary yet)`.
- Generated text holds no date. Running the generator twice gives the same bytes.
- Private pages never appear in the export's indexes: not by name, by summary or in a count.
- Nothing changes for a wiki that has no `indexes/index-*.md` yet (the gate).
- Tests inject collaborators as parameters. Never monkeypatch a default argument.
- Stage explicit paths only. Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- The wiki suite is `cd wiki && uv run --extra dev pytest -q` (903 pass at the start). The box suite is `cd box && uv run --no-project --with pytest python -m pytest -q` (348 pass at the start).
- After each task's tests pass, commit. Then break the code as each test's "Catches" note says, confirm that the test fails, and restore the file with `git checkout -- <file>`.

## Review Focus

1. A page whose only tag is missing from `TAGS.md`, or whose type is missing or unknown, must still be listed (Task 2).
2. An agent saves a real page as `indexes/foo.md`: it must survive a sync and stay searchable (Tasks 1, 2 and 4).
3. An agent writes a summary with `[[links]]`, an empty summary, or one the parser reads as a list: the index must show plain text or `(no summary yet)`, and the run must not crash (Task 2).
4. After the migration, Hermes adds a page the old way, with a line in `index.md` and no summary: the page is kept and listed, and the line is discarded (Task 4).
5. `TAGS.md` is empty or missing for one run: the generator must fail without touching the existing indexes (Task 2).

## Files

| File | Change |
|---|---|
| `wiki/hermes_wiki/schema.py` | `summary` key, `SUMMARY_MAX`, `is_infra`, `tag_descriptions` |
| `wiki/hermes_wiki/pages.py`, `frontmatter.py` | use `is_infra`; always quote `summary` |
| `wiki/hermes_wiki/repospage.py`, `todopage.py` | fixed summaries |
| `wiki/hermes_wiki/indexes.py` (new) | build, write, migrate |
| `wiki/hermes_wiki/cli.py` | `indexes` subcommand |
| `wiki/hermes_wiki/export.py`, `worklist.py`, `search.py`, `mcp_server.py` | use the above |
| `box/boxlib.py` | its own copy of the infrastructure rule |
| `droplet/wiki-git-sync.sh`, `droplet/hermes-wiki-sync.sh` | discard, generate, commit; mount the package |
| `wiki/seed/CONVENTIONS.md`, `droplet/wiki-curator-prompt.md`, `runbooks/wiki.md` | instructions |

---

### Task 1: The `summary` key and the infrastructure rule

**Files:**
- Modify: `wiki/hermes_wiki/{schema,pages,frontmatter,repospage,todopage}.py`, `box/boxlib.py:370-378`
- Test: `wiki/tests/{test_schema,test_frontmatter,test_search,test_reposcan,test_repospage,test_todopage}.py`, `box/tests/test_gated_verbs.py:141`

**Interfaces:**
- Produces: `schema.SUMMARY_MAX = 300`; `schema.is_infra(name: str) -> bool`; `schema.tag_descriptions(root: Path) -> dict[str, str]` (file order, `""` when a line has no description, `{}` for a missing or symlinked `TAGS.md`). `Page.infra` is `is_infra(name)`.

- [ ] **Step 1: Write the failing tests**

```python
# test_schema.py
def test_summary_key_keeps_page_public():  # Catches: summary not added to PAGE_KEYS
    assert not schema.is_private({"type": "topic", "tags": ["coding"], "summary": "x"}, {"coding"})

@pytest.mark.parametrize("name,infra", [
    ("index", True), ("TAGS", True), ("indexes/index-coding", True), ("indexes/index-research-results", True),
    ("indexes/foo", False), ("index-coding", False), ("nights/index-coding", False), ("indexes/index-a/b", False)])
def test_is_infra(name, infra):  # Catches: treating all of indexes/ as infrastructure; match() for fullmatch()
    assert schema.is_infra(name) is infra

def test_tag_descriptions(tmp_path):  # Catches: losing order or the text after the dash
    (tmp_path / "TAGS.md").write_text("# Tags\n\n- tig — the TIG fleet — and machines\n- box\n")
    assert list(schema.tag_descriptions(tmp_path).items()) == [("tig", "the TIG fleet — and machines"), ("box", "")]
    assert schema.load_tags(tmp_path) == {"tig", "box"}

# test_frontmatter.py
@pytest.mark.parametrize("s", ['plain', 'a: b # c', 'says "no" twice', "it's 5 – 6"])
def test_summary_is_always_quoted_and_round_trips(s):  # Catches: quoting only when _scalar sees a special character
    text = dump({"type": "topic", "summary": s}, "body\n")
    assert 'summary: "' in text
    assert parse(text) == ({"type": "topic", "summary": s}, "body\n")
```

| Other test | Asserts | Catches |
|---|---|---|
| `test_search.py::test_generated_indexes_are_skipped` | with `indexes/index-cost.md` and `indexes/foo.md` both holding a unique word, `search` returns only `indexes/foo`, and `read("indexes/index-cost")` raises `PageNotFound` | `Page.infra` still using `INFRA_PAGES` |
| `test_reposcan.py::test_generated_indexes_do_not_stop_the_scan` | the page scan that raises `unparsed frontmatter, cannot classify` (`reposcan.py:299`) accepts a wiki with `indexes/index-ops.md`, and still raises for `indexes/foo.md` without frontmatter | the repo registry failing on every run after the migration |
| `test_repospage.py`, `test_todopage.py` | `parse(render(...))[0]["summary"]` equals the exact value from Step 3, for the public and the private repo page and for an empty todo store | a missing or swapped summary |
| `test_gated_verbs.py::test_build_context_drops_bad_names` | `indexes/index-coding`, present in the export, is in `dropped` | not updating `boxlib` |

- [ ] **Step 2: Run both suites.** Expected: the new tests fail and the old ones pass.

- [ ] **Step 3: Implement**
  - `PAGE_KEYS` gains `"summary"`. `is_infra` is `name in INFRA_PAGES` or a `fullmatch` of `indexes/index-[a-z0-9-]+`. `load_tags` becomes `set(tag_descriptions(root))`. A description is the rest of the line with leading spaces and one `—` or `-` removed.
  - `frontmatter.dump` always double-quotes the `summary` key with the existing `\"` escape.
  - `boxlib._context_page_text` also drops names that fullmatch `indexes/index-[a-z0-9-]+`.
  - Fixed summaries: `repos` is `every repo, what it is for and where it is checked out`; `repos-private` is `private repos, what they are for and where they are checked out`; `agent-todos` is `open follow-ups that agents left for the owner`.

- [ ] **Step 4: Run both suites.** Expected: all pass.
- [ ] **Step 5: Commit** as `feat(wiki): summary frontmatter key and infrastructure rule for generated indexes`.

---

### Task 2: The generator and its command

**Files:**
- Create: `wiki/hermes_wiki/indexes.py`, `wiki/tests/test_indexes.py`
- Modify: `wiki/hermes_wiki/cli.py`

**Interfaces:**
- Consumes: Task 1.
- Produces:
  - `indexes.build(pages: list[Page], tags: dict[str, str]) -> dict[str, str]`, pure, with keys `index.md` and `indexes/index-<tag>.md`. It ignores infrastructure pages and does not raise on empty input.
  - `indexes.enabled(root: Path) -> bool`: at least one `indexes/index-*.md` file exists.
  - `indexes.generate(root: Path) -> int`: the number of files written or deleted. Raises `indexes.IndexesError`.
  - `indexes.plain(text: str) -> str`: `[[a]]` becomes `a`, `[[a|b]]` becomes `b`.
  - `hermes-wiki indexes --root DIR` (`needs_config=False`): exit 0, or exit 1 with `hermes-wiki: indexes: <reason>` on stderr.

Exact output, for the front page and one subindex:

```
# Hermes Wiki — Index
<!-- Generated from page frontmatter. Edits are lost; change the page's summary or tags instead. -->

- [[index-cost]] (2) — spend and budgets
- [[index-untagged]] (1) — pages with no tag
```

```
# cost
<!-- Generated from page frontmatter. Edits are lost; change the page's summary or tags instead. -->

## project
- [[alpha]] — (no summary yet)

## decision
- [[beta]] — (no summary yet)
```

Rules:
- Tags sort by page count, highest first, then by name. `untagged` is always last. A tag with no pages gets no file and no line. A tag with no description has no dash after its count.
- `TYPE_ORDER = ("project", "topic", "decision", "how-to", "org", "person", "commitment", "log")`, then `unsorted` for a missing or unknown type. Pages sort by name within a type.
- Tags are read with `schema.tag_list`. A page is listed under each of its tags that is in `tags`, once per tag, and under `untagged` when there is none.
- A summary that is missing, empty or not a string counts as no summary.

- [ ] **Step 1: Write the failing tests** in `test_indexes.py`, using `build_wiki`

| Test | Asserts | Catches |
|---|---|---|
| `test_type_order_covers_every_type` | `set(TYPE_ORDER) == schema.PAGE_TYPES` | a type missing from the order |
| `test_exact_output` | `index.md` and one subindex equal full expected strings, on a fixture with two tags of equal count and one tag without a description | a wrong sort, a date in the output |
| `test_page_with_two_tags_is_in_both` | `alpha` is in `index-hermes` and `index-cost` | using only the first tag |
| `test_every_page_is_listed` | for pages with no frontmatter, `tags: []`, only an unknown tag, an unknown type, and `tags: [cost, cost]`: each is in at least one subindex, and the last is there once | dropping unusual pages; duplicates |
| `test_summary_text` | `see [[gamma]] and [[beta\|b]]` is listed as `see gamma and b`; `summary: ""` and `summary: [a, b]` give `(no summary yet)` | not calling `plain`; a crash on a list |
| `test_generate_is_idempotent` | the first call returns > 0, the second returns 0, and the bytes are the same | always rewriting |
| `test_generate_removes_only_stale_indexes` | `indexes/index-old.md` is deleted; `indexes/foo.md` is kept and listed as page `indexes/foo` | deleting everything in `indexes/` |
| `test_generate_fails_without_writing` | after one good run, with `TAGS.md` missing, with it empty, with no pages, and with `indexes` as a symlink to a directory: `IndexesError`, and every file keeps its bytes | a partial or empty index |
| `test_cli_indexes` | exit 0 writes the files; a missing `TAGS.md` gives exit 1 and the stderr prefix | a swallowed error |

- [ ] **Step 2: Run** `cd wiki && uv run --extra dev pytest -q tests/test_indexes.py`. Expected: an import error.
- [ ] **Step 3: Implement.** `generate` builds everything before it writes. It writes each changed file to a temporary name without the `.md` suffix and then calls `os.replace`.
- [ ] **Step 4: Run the wiki suite.** Expected: all pass.
- [ ] **Step 5: Commit** as `feat(wiki): generate the front page and per-tag indexes`.

---

### Task 3: The public export

**Files:**
- Modify: `wiki/hermes_wiki/export.py`
- Test: `wiki/tests/test_export.py`

**Interfaces:**
- Consumes: `indexes.build`, `schema.tag_descriptions`.

- [ ] **Step 1: Write the failing tests**
  - `test_export_indexes_hold_public_pages_only`: the fixture has a private topic page `secretpage` tagged `[cost, finance]` with summary `SECRET-SUMMARY`, and `finance` is in `TAGS.md`. The source wiki has been through `indexes.generate`. In the export, no index file contains `secretpage`, `gamma` or `SECRET-SUMMARY`; `indexes/index-finance.md` and `indexes/index-people.md` do not exist; `index.md` has `[[index-cost]] (2)`. Catches: building from all pages, and copying the source's `indexes/`.
  - `test_link_to_a_generated_index_becomes_text`: a public page that links `[[index-people]]` is exported without the brackets. Catches: treating source subindexes as visible.
  - `test_v4_export_is_rebuilt_by_v5`, modelled on `test_v3_export_is_rebuilt_by_v4`. Catches: not bumping `FILTER_VERSION`.
  - Replace the three tests that filter `index.md` lines (`test_index_lines_filtered`, `test_index_line_with_mixed_links_dropped`, `test_index_keeps_only_blank_heading_and_fully_visible_link_lines`) with `test_hand_written_index_is_ignored`: prose in the source `index.md` is absent from the export. Catches: still copying source lines. Keep the symlink tests as they are.
- [ ] **Step 2: Run** `cd wiki && uv run --extra dev pytest -q tests/test_export.py`. Expected: the new tests fail.
- [ ] **Step 3: Implement.** Write `build(exported, tag_descriptions(src))` into the new export, and delete `_index_line_public`. `visible_pages` is the exported pages plus the pages named in `INFRA_PAGES`, without the source subindexes. Set `FILTER_VERSION = "filter-v5"`.
- [ ] **Step 4: Run the wiki suite.** Expected: all pass.
- [ ] **Step 5: Commit** as `feat(wiki): build the public export's indexes from public pages only`.

---

### Task 4: The droplet sync

**Files:**
- Modify: `droplet/wiki-git-sync.sh`, `droplet/hermes-wiki-sync.sh:31-36`
- Test: `wiki/tests/test_sync.py`, `box/tests/test_wiki_sync_alert.py`

**Interfaces:**
- Consumes: `python3 -m hermes_wiki indexes --root DIR`, found through `PYTHONPATH`.

- [ ] **Step 1: Write the failing tests.** In `test_sync.py`, add a fixture `indexed` whose origin holds a `build_wiki` tree that has been through `indexes.generate`, and whose env adds `PYTHONPATH=<repo>/wiki`.

| Test | Asserts | Catches |
|---|---|---|
| `test_truncated_index_is_rebuilt` | cut `index.md` to 2 lines and delete one subindex, then run: rc 0, `discarded local edits` on stderr, both files are whole again on the droplet, and origin has no new commit | no restore step |
| `test_new_page_is_indexed_in_the_same_run` | a new page with a summary: after one run, origin's subindex has its line, and the last commit is `wiki: regenerate indexes` | no generate step, or one before the snapshot |
| `test_outside_page_is_indexed` | a page pushed from `outside` is in origin's subindex after one run | generating before the pull |
| `test_old_style_page_is_kept` | a page without a summary plus a hand-added `index.md` line: the page is at origin, listed as `(no summary yet)`, and the added line is gone | losing the page with the line |
| `test_page_saved_in_indexes_is_kept` | untracked `indexes/foo.md` reaches origin; `indexes/index-zzz.md`, untracked or staged, does not | cleaning all of `indexes/` |
| `test_without_indexes_nothing_is_generated` | the plain `repos` fixture with a new `index.md`: the file reaches origin and no `indexes/` appears | removing the gate |
| `test_failing_generator_still_pushes_pages` | delete `TAGS.md` at origin, edit a page on the droplet, then run: rc 1, stderr has `FATAL: index generation failed`, the page edit is at origin, and the indexes are unchanged there | failing before the push; hiding the error |
| `test_undo_switches_the_generator_off` | `outside` restores a hand-written `index.md` and removes `indexes/index-*.md`; two runs on the droplet leave that `index.md` at origin and create no `indexes/` | a gate that uses the HEAD from before the pull |

  In `test_wiki_sync_alert.py`: the logged docker argv contains a mount `<src>:/opt/wiki:ro` where `os.path.realpath(<src>)` is this repo's `wiki/`, and `PYTHONPATH=/opt/wiki`. Catches: a package the container cannot import.

- [ ] **Step 2: Run** `cd wiki && uv run --extra dev pytest -q tests/test_sync.py` and `cd box && uv run --no-project --with pytest python -m pytest -q tests/test_wiki_sync_alert.py`. Expected: the new tests fail, except `test_without_indexes_nothing_is_generated` and `test_undo_switches_the_generator_off`, which guard behaviour that the new code must not break.

- [ ] **Step 3: Implement.** The shell details matter here, so the code is fixed. It was run against these scenarios on 2026-12-17 with a stub generator. Before `in_progress()`:

```bash
repo=$PWD
subindexes=':(glob)indexes/index-*.md'

# The generated indexes are on once HEAD holds a subindex (the migration commit adds them).
# A substitution, not `| grep -q`: grep -q stops reading early, and pipefail would turn
# git's SIGPIPE into "off".
indexes_on() {
  [ -n "$(git ls-tree --name-only HEAD indexes/ | grep -E '^indexes/index-[a-z0-9-]+\.md$')" ]
}
```

  After the `agent-todos` loop and before the snapshot's `git add`:

```bash
# No agent writes an index: put back HEAD's copies and drop new ones. Other files in indexes/ stay.
if indexes_on; then
  paths=("$subindexes")
  if git cat-file -e HEAD:index.md 2>/dev/null; then paths+=(index.md); fi
  if [ -n "$(git status --porcelain -uall -- "${paths[@]}")" ]; then
    git restore --staged --worktree --source=HEAD -- "${paths[@]}"
    git clean -qf -- "$subindexes"
    echo "discarded local edits to the generated indexes" >&2
  fi
fi
```

  After the pull block and before the push block. `cd /` keeps files in the wiki off Python's import path:

```bash
generated=0
if indexes_on; then
  if (cd / && python3 -m hermes_wiki indexes --root "$repo") >/dev/null; then
    git add -A -- index.md indexes
    if ! git diff --cached --quiet -- index.md indexes; then
      git commit -q -m "wiki: regenerate indexes" -- index.md indexes
    fi
  else
    generated=1
  fi
fi
```

  At the end of the script:

```bash
if [ "$generated" -ne 0 ]; then
  echo "FATAL: index generation failed (see the error above); the pages were still synced" >&2
  exit 1
fi
```

  In `hermes-wiki-sync.sh`, add `-v "$here/../wiki:/opt/wiki:ro"` and `-e PYTHONPATH=/opt/wiki` to the `docker run`.

- [ ] **Step 4: Run both suites.** Expected: all pass.
- [ ] **Step 5: Commit** as `feat(droplet): regenerate the wiki indexes in every sync`.

---

### Task 5: Worklist lint and search

**Files:**
- Modify: `wiki/hermes_wiki/worklist.py:131-162`, `wiki/hermes_wiki/search.py:55-100`, `wiki/hermes_wiki/mcp_server.py:37`
- Test: `wiki/tests/test_worklist.py`, `wiki/tests/test_search.py`

**Interfaces:**
- Consumes: `indexes.enabled`, `schema.SUMMARY_MAX`.
- Produces: lint problems `missing summary`, `summary is N characters, over 300`, `summary contains a [[link]]`. Search hits gain `"summary": str | None`.

- [ ] **Step 1: Write the failing tests**
  - `test_lint_summary_problems`: with a file `indexes/index-ops.md` present, pages with no summary, an empty one, 300 characters, 301 characters, and a link give exactly the expected problem or none. Infrastructure pages and pages without frontmatter get none. Catches: `>=` for `>`, and reporting indexes.
  - `test_no_summary_lint_before_the_migration`: the same wiki without `indexes/` gives no summary problem. Catches: removing the gate.
  - `test_search_matches_summary`: a word found only in a summary gives that page, with its `summary` and `lines == []`. Two words, one in the summary and one in the body, match. A page without a summary has `summary is None`. A private page's summary is not found with `public_only=True`. Catches: searching the body only, requiring all words in one place, or matching before the privacy filter.
  - In `test_worklist.py`, remove the assertions about `missing from index.md` and `index line points to missing page` (in `test_lint_finds_broken_link_and_missing_index_line` and `test_lint_other_problems`). Keep each test's other assertions, and correct the counts they use.
- [ ] **Step 2: Run** `cd wiki && uv run --extra dev pytest -q tests/test_worklist.py tests/test_search.py`. Expected: the new tests fail.
- [ ] **Step 3: Implement.** Delete the index-line checks from `_lint`, which takes a new `summaries: bool` argument set from `indexes.enabled(root)`. In `search`, every term must be in the body or the summary, and the count is the sum over both. The MCP docstring says that words match the summary and the body, and that hits include the summary.
- [ ] **Step 4: Run the wiki suite.** Expected: all pass.
- [ ] **Step 5: Commit** as `feat(wiki): lint and search page summaries`.

---

### Task 6: The migration

**Files:**
- Modify: `wiki/hermes_wiki/indexes.py`, `wiki/hermes_wiki/cli.py`
- Test: `wiki/tests/test_indexes.py`

**Interfaces:**
- Consumes: Tasks 1 and 2.
- Produces: `indexes.migrate(root: Path) -> list[str]` (report lines). Raises `IndexesError`, whose message lists every problem, one per line. `hermes-wiki indexes --root DIR --migrate` prints the report.

Behaviour:
- An entry is a line `- [[name]] — summary`, also with an alias (`[[name|alias]]`) or with `-` or `–` as the dash. Names resolve with `pages.resolve`. Any other line that starts with `- ` is a problem.
- `summary: "<text>"` goes in as the last line before the closing `---`, with that line's own line ending. The text has been through `plain` and has `"` escaped as `\"`. Every other byte of the file stays the same, so files are read and written with `newline=""`.
- A page that already has a `summary` is left as it is and needs no entry. `GENERATED_PAGES = ("agent-todos", "repos", "repos-private")` are never edited. One without a summary gives the report line `skipped <name>: its renderer writes the summary`.
- Problems, all collected before anything is written:
  - the wiki already has subindexes, or `TAGS.md` is missing or empty (so that `generate` cannot fail after the pages are written);
  - an entry with no page, two entries for one page, or an entry with no text;
  - a page with neither an entry nor a summary, with no frontmatter, or that is not valid UTF-8;
  - a changed body or changed private/public status when the new text is parsed again (this happens when the closing `---` moves past the parser's 40-line limit);
  - a public page whose raw summary links to a private page.
- With no problems, it writes the pages and then calls `generate`.

- [ ] **Step 1: Write the failing tests.** `build_wiki`'s `delta` page has no frontmatter, so override it in these fixtures.

| Test | Asserts | Catches |
|---|---|---|
| `test_migrate_moves_summaries` | summaries with `"`, `: `, ` # ` and a `[[link]]` read back as plain text through `parse`. Removing the `summary:` line from each file gives back the original bytes, including a CRLF file and one with a `---` line in its body. `is_private` is the same for every page, and the subindexes exist | rewriting whole pages; inserting at the wrong `---`; changing line endings |
| `test_migrate_aborts_and_writes_nothing` (one case per problem above) | `IndexesError` names the page or file, and every file in the tree keeps its bytes | a dropped check; writing before checking |
| `test_migrate_reports_every_problem` | two problems are both in the message | stopping at the first |
| `test_migrate_leaves_existing_and_generated_pages` | a page with its own summary and no entry is unchanged; `repos.md` is unchanged and reported | overwriting a newer summary |

- [ ] **Step 2: Run** `cd wiki && uv run --extra dev pytest -q tests/test_indexes.py`. Expected: the new tests fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the wiki suite.** Expected: all pass.
- [ ] **Step 5: Try it on a real copy.** Run `git -C ~/.local/share/hermes-wiki fetch`, clone that repo into a scratch directory, check out the fetched `origin/main` commit there, and run `--migrate` on the clone. Expected: exit 0 and a `skipped` line for each generated page that has no summary yet. `git diff --stat` shows one added line in every other page. Then run `indexes --root` again, which must change nothing. Report page counts only: the wiki is private, so its page names and summaries stay out of the PR. Never push that clone.
- [ ] **Step 6: Commit** as `feat(wiki): migrate index.md summaries into page frontmatter`.

---

### Task 7: Instructions and runbook

**Files:**
- Modify: `wiki/seed/CONVENTIONS.md` (not `CONVENTIONS.before.md`), `droplet/wiki-curator-prompt.md`, `runbooks/wiki.md`
- Test: `wiki/tests/test_seed.py:111-125`, `wiki/tests/test_worklist_shim.py:282-291`

- [ ] **Step 1: Update the tests first.** `test_conventions_keeps_every_existing_rule` expects the new rule below in place of the `index.md` line rule, and keeps its other needles, including `[[wikilink]]`. `test_curator_prompt_withheld_and_infra_rules` expects the sentence ``Never edit `index.md` or any `indexes/index-*.md` file; a script writes them.`` in place of the `index.md` part of the old one, and asserts that the prompt has no `add its line to`.
- [ ] **Step 2: Run** `cd wiki && uv run --extra dev pytest -q tests/test_seed.py tests/test_worklist_shim.py`. Expected: those two tests fail.
- [ ] **Step 3: Edit the texts.**
  - `CONVENTIONS.md`, the rule that replaces the one-line-entry bullet:

    ```
    - Every page has a one-line `summary` in its frontmatter. `index.md` and the
      `indexes/index-*.md` files are generated from it within 15 minutes. Never
      edit them: the next sync discards the edit.
    ```

    The frontmatter example gains `summary: "the droplet harness: deploys, cron jobs and skills"`. The key list gains: `summary` (required): what the page holds, in one line of plain text, at most 300 characters, always in double quotes, with no `[[links]]`. The "Index" section describes the front page and the subindexes in three sentences and keeps the word `[[wikilink]]`. The list of files without frontmatter gains `indexes/index-*.md`.
  - The curator prompt: **Create** says to give the page frontmatter with a `summary`. The page keys gain `summary`, always in double quotes. **backfill** also writes a summary. **lint** drops the index-line work and says how to fix the three summary problems. The last paragraph about the shape of `index.md` is replaced by the sentence from Step 1. Extending a page includes updating its `summary` when it no longer fits.
  - `runbooks/wiki.md`: a section "Generated indexes" covering what writes them, the gate, the undo commands from the spec, what `FATAL: index generation failed` means (read the line above it; usually `TAGS.md`), and a rollout table that Task 8 fills in.
- [ ] **Step 4: Run both suites.** Expected: all pass. `grep -rn "index\.md" wiki/seed/CONVENTIONS.md droplet/wiki-curator-prompt.md` shows no line that tells an agent to edit it.
- [ ] **Step 5: Commit** as `docs(wiki): tell agents to write summaries and leave the indexes alone`.

Then open the PR and take it through `review-pr`.

---

### Task 8: Rollout (the top-level session with the owner, not a subagent)

Each step needs the one before it. Record each result in the runbook's table.

- [ ] **Step 1: Merge** once the owner agrees. Wait for `harness-pull` to log `deployed <sha>`. On the droplet, in the sandbox container with `/opt/wiki` mounted, `schema.is_private({"type": "topic", "tags": ["coding"], "summary": "x"}, {"coding"})` prints `False`. The next sync prints `pushed` or `no changes`.
- [ ] **Step 2: Deploy the box** (the owner approves `deploy <sha>`). Run the same check there, then start `wiki-mirror.service`. The exported page count is the same as before the deploy.
- [ ] **Step 3: Update the laptop last**: pull `~/.local/share/hermes-harness-wiki` and run `wiki/install-laptop.sh`. Run `hermes-wiki repos` and one real `hermes-wiki todo` change. On GitHub, `repos.md`, `repos-private.md` and `agent-todos.md` have a `summary`. The laptop must be done before Step 5: the old repo registry stops with `unparsed frontmatter` on any page it does not know as infrastructure, and it would not know the subindexes.
- [ ] **Step 4: Prepare.** Ask the owner to leave the Obsidian vault alone for a few minutes, and check that `git -C ~/hermes-wiki status --short` is empty and that the vault is level with `origin/main`. Check that `hermes cron list` shows nothing due in the next 15 minutes. Record the wiki's `HEAD`. Start Step 5 only if there is time to finish the `CONVENTIONS.md` and curator prompt updates of Step 7 in the same sitting and before the next curator run at 01:00 UTC. Otherwise, pause the curator job `c13398050405` first and resume it after those two updates (runbook, "Migration"). The live texts do not allow the `summary` key until then, so a curator run could remove the migrated summaries.
- [ ] **Step 5: Migrate on the droplet**, as one script that starts the timer again on every exit path:
  1. Stop `hermes-wiki-sync.timer`, then wait until `hermes-wiki-sync.service` is inactive, because stopping the timer does not stop a run in progress.
  2. Start `hermes-wiki-sync.service` and check that it succeeded.
  3. Run `python3 -m hermes_wiki indexes --root /wiki --migrate` in `hermes-sandbox:latest` with `--network=none`, the wiki mounted read-write at `/wiki`, and the package read-only at `/opt/wiki` with `PYTHONPATH=/opt/wiki`.
  4. Start `hermes-wiki-sync.service` again and check that it pushed.

  If the migration aborts, it has written nothing: fix the listed pages and repeat. If the second sync exits 3, resolve the conflict by hand and keep both the `updated` and the `summary` lines.
- [ ] **Step 6: Check.** Every page at `origin/main` is in at least one subindex. The next timer run prints `no changes` or a normal `pushed`. On the box, a fresh export's indexes hold none of the private page names from the laptop clone. `hermes-wiki repos --dry-run` works on the laptop. The vault pulls cleanly, and the owner looks at `index.md` in Obsidian.
- [ ] **Step 7: Update the live instructions.** The first two updates, `CONVENTIONS.md` and the curator prompt, belong to the same sitting as Step 5 and must be done before the next 01:00 UTC run, unless the curator job is paused. The commands are in the runbook, "Migration". Run `hermes-wiki seed --force`, after checking that the live `CONVENTIONS.md` still equals the previous seed. Update the prompt of cron job `c13398050405` from the repo file, after the scanner check in runbook step 3. In the prompt of `276a7f0d6b36`, remove the check for an `index.md` line. Back up and edit these skills on the droplet, under `~/.hermes/skills/`: `research/autoresearch-paper-review`, `web-content-extraction`, `media/video-claim-analysis`, `note-taking/second-brain-wiki` (several places), `email/gmail-management`, `finance/evaluating-trading-edge-claims`. Afterwards `grep -rn "index\.md" ~/.hermes/skills --include=*.md` outside `.archive/` shows only lines that say not to edit it.
- [ ] **Step 8: Check the next curator run** after 01:00. Its report must not mention index lines, and each of the 9 summaries over 300 characters must be shorter or still listed under `lint`. Set a `remind-owner` ping for this check if the session ends first.
