# One-line agent todos on the page, then owner summaries (design, 2026-11-30)

Short design. Part 1 of 2: part 2 (the research partner as project manager for these todos)
is planned for research-assistant `docs/ai/specs/2026-11-30-partner-todo-manager-design.md`
(not written yet as of 2026-11-30) and reads `todo show` and the field added in step B.

## Why

The owner finds `agent-todos.md` too verbose to scan. MEASURED 2026-11-30 from
`~/hermes-wiki/agent-todos.jsonl` and `agent-todos.md` (last data commit e261830):

| claim | value | source |
|---|---|---|
| open items | 43 (0 suggested) | jsonl, `status` |
| detail lines per open item | median 5, max 13 | jsonl, `details` |
| title length, open items | median 91, max 118 characters; 8 of 43 are ≤ 80 | jsonl, `title` |
| page length | 387 lines: 55 item lines, 303 detail lines | `wc -l`, `grep -c '^- \['`, `grep -c '^  - '` |

The page prints every detail line under every item (`todopage._item`). Details are useful to
agents, not to the owner reading the list. Removing them takes the page's item lines from
about 358 to 55. That is most of the gain, and needs no schema change.

## Goals

Two steps, shipped separately.

**Step A (page only, no schema change):**

- `agent-todos.md` shows one line per item: title, project or date, and id. No detail lines.
- `hermes-wiki todo show <id>` prints one item in full (title, details, checks, status), so
  agents and `ra todo-show` (part 2) can read the details.

**Step B (summary field, after every client runs step B code):**

- Each item can carry a `summary`: one line, at most 80 characters, written for the owner.
- The page line uses the summary instead of the title when there is one.
- The 43 open items (and any `suggested` ones) get summaries in one backfill.

Step B is decided after the owner has read the step A page for a while. If titles on one line
are short enough, step B is dropped.

## Non-goals

- A model that rewrites summaries automatically (nightly or otherwise). The agent that writes
  the item writes the summary.
- Collapsible details in Obsidian. Details leave the page; `todo show` is how to read them.

## Design, step A

- `todopage._item` renders `- [ ] {title} ({head}, id {id})` and no detail lines. The one lead
  line under "Probably done, confirm" (curator reason) and "Recently done" (close reason)
  stays. The tick regex `^- \[([ xX])\] .* id ([0-9a-f]{6})\)` still matches, so owner ticks
  keep importing.
- `todo show <id>` prints the full record as text; `--json` prints the record object (all
  fields, so step B's `summary` appears without further change). Unknown id exits 1. Refused
  on a `public_only` wiki with exit 2, like `list`.
- Readers learn that details moved: a visible line under the generated header comment says
  ``Details of an item: `hermes-wiki todo show ID` ``. (Not inside the `_NOTE` HTML comment:
  Obsidian's reading view hides comments.)
- Until every client runs step A code, a write from an older client renders details again.
  Ticks import from either format, so this is cosmetic; the plan's rollout upgrades the
  laptop, box and droplet.

## Design, step B

- `Record` gains `summary: str = ""`. The JSONL codec accepts a line without it, and rejects a
  non-string, a control character (`_CONTROL`, which covers newlines), or more than 80
  characters. Secret scan: `find_secrets` on the summary, as `_validate_reason` does for close
  reasons (`validate` takes only title and details, so it is not reused as is).
  `dumps` omits the key when the summary is empty, so items without one write the same bytes as
  today.
- `todo add --summary TEXT` and `todo edit <id> --summary TEXT`. `edit --summary ""` clears
  it. `add` without `--summary` still succeeds and prints a warning to stderr: agents running
  from instructions written before this change don't know the flag, and refusing would drop
  their todos. Agent call: owner, 2026-11-30, enforced through the standing instructions, not
  the code.
- In the `NotMigrated` fallback of `cmd_add`, `--summary` is ignored with the same `IGNORED`
  warning as `--project` and `--done-when`.
- `todopage._item` renders `- [ ] {summary or title} ({head}, id {id})`.
- `todo list` prints the summary column when present; `--json` carries the field.
- Instructions: the global `~/.claude/CLAUDE.md` "Todo items" block and hermes-harness
  `runbooks/wiki.md` "Todo items" add `--summary` to the example and say: one line, at most 80
  characters, what to do in plain words, no personal data (the summary and details are shown
  to the research partner on tig-adi, part 2). Any other prompt that tells an agent to run
  `todo add` gets the same line. On 2026-11-30, `grep -rn 'todo add'` outside tests and
  `docs/ai/` finds `runbooks/dispatch.md:437` and `runbooks/wiki.md`; re-run it at build time.

## Rollout, step B

Older clients cannot read a file that contains `summary`. `todorecords._record` rejects any
key it doesn't know (`unknown field ...`), and `loads` fails the whole file on one bad line.
One record with a summary would stop `todo add`, `done`, `edit` and `list` on every
older client and stop the droplet `todo-nightly` job.

Order:

1. Merge step B. No summary is written yet: nothing passes `--summary`, and `dumps` omits the
   empty field, so the file is unchanged.
2. Upgrade every client that reads `agent-todos.jsonl` (runbooks/wiki.md lists the laptop,
   the box, and the droplet nightly job). On each one, `hermes-wiki todo add --help` lists
   `--summary`. Paste that output per machine before step 3.
3. Then update the instructions (CLAUDE.md, runbooks) so agents start passing `--summary`.
4. Then run the backfill.

If a client is found later that was missed, the fix is upgrading it, not removing summaries.

## Backfill, step B

One session drafts summaries for every open and suggested item into a TSV
(`id<TAB>project<TAB>summary`), shows it to the owner, applies the approved lines with
`todo edit --summary` in one batch, and reports how many were applied. Agent call: the owner
checks the table before anything is written.

## Approaches considered

- **Details off the page first (step A), owner summary second (step B) (chosen).** Step A
  carries no rollout risk and removes about 300 of the page's 387 lines. Step B is judged
  on the step A page.
- Summary field and details off the page in one change: couples the low-risk page change to
  the client-upgrade rollout.
- Rewriting titles shorter: titles are what agents search with `todo list` and recognise in
  their own earlier items; shortening them for the owner loses that.
- Nightly model summarisation: another moving part and a drift source for no gain over the
  writer adding one line.

## Tests (what each catches)

Step A:

- Page: an item with three details renders exactly one line, and none of the detail texts
  appear on the page (catches details still printed).
- Page: suggested and recently-done items keep their one lead line (catches the lead line
  dropped with the details).
- Ticks: tick a line rendered by the new `_item`, run an import, the record is done (catches a
  render change that breaks `_TICK`).
- `show`: prints the title, every detail line, and each check (catches a `show` that prints
  only the title); unknown id exits 1; `public_only` wiki exits 2.

Step B:

- Codec: round-trip with and without `summary`; a record with an empty summary dumps without
  the key (catches a `dumps` change that would break older clients before rollout); rejects 81
  characters, a newline, a non-string (catches a missing length or type check, or a codec that
  drops the field).
- Secret scan: a summary containing a token pattern is rejected (catches summary skipping
  `find_secrets`).
- Page: an item with a summary renders the summary and not the title; an item without one
  renders its title (catches summary ignored, or the title fallback lost).
- Ticks: a summary containing `id abc123)` still imports the tick under the item's real id
  (catches a non-greedy `_TICK` change that picks the first id).
- `add` without `--summary` warns and still writes; `edit --summary ""` clears the field.

## Left to the builder

Exact `show` text layout; whether `list` truncates long titles when there is no summary.
