# Generated wiki indexes

Status: approved by the owner on 2026-12-17, with the rollout changes made the same day.

## Why

On 2026-12-15 Hermes added a page to the wiki, read the first 8 lines of `index.md`, and wrote
those 8 lines back as the whole file. The index went from 385 entries to 3 (hermes-wiki
`5296734`). We restored it by hand on 2026-12-17 (`4dbdeea`). The curator could not repair it,
because the one-line summaries exist only in the index.

The flat index is also a poor fit for how the wiki is used. Agents search instead of reading it,
so its main reader is the owner, browsing in Obsidian, and a list of 398 lines is hard to browse.

## Goals

- `index.md` is a short front page that links to one subindex per tag.
- A script writes all of these files, so no agent edits an index and a damaged one is rebuilt on
  the next run.
- Every page carries its own summary.

Not goals: a new tag scheme, changes to how pages are split, or hand-picked sections on the front
page. The design fails if a private page's name or summary reaches the box.

## What the owner sees

`index.md`:

```
# Hermes Wiki — Index
<!-- Generated from page frontmatter. Edits are lost; change the page's summary or tags instead. -->

- [[index-coding]] (146) — coding agents, repos, tooling and development practice
- [[index-research-results]] (93) — measured experimental findings and results
- [[index-tig]] (69) — the TIG fleet and its machines
...
- [[index-untagged]] (25) — pages with no tag
```

`indexes/index-coding.md`:

```
# coding
<!-- Generated ... -->

## project
- [[chain]] — <summary>

## topic
...
```

- Tags are sorted by page count, then by name. Descriptions come from `TAGS.md`. A tag with no
  pages is left out.
- Pages are grouped by type in a fixed order and sorted by name within a type. A page with two
  tags is listed in both subindexes.
- The files are named `index-<tag>` because `chain`, `fleet` and `talos` are already page names,
  so `[[chain]]` would be ambiguous in Obsidian.
- A page without a summary is listed with "(no summary yet)".

## Approaches

1. **Generated per-tag subindexes (chosen).** The owner agreed to this on 2026-12-17. It needs a
   new frontmatter key and a migration.
2. **Subindexes that agents maintain.** This needs no code, but an agent can still overwrite one,
   and it has to pick the right file for every new page.
3. **Keep the flat index and refuse commits that shrink it.** This is the smallest change, but the
   index stays hard to browse and the summaries still have only one copy.

## Design

### The `summary` key

We add `summary` to `PAGE_KEYS` in `schema.py`. It is one line, always written in double quotes
because most summaries contain a colon, a hash or a quote, and it holds plain text with no
`[[links]]`. The worklist reports a page whose summary is missing, is longer than 300 characters,
or contains a `[[link]]`, and the curator fixes it. If a public page's summary links to a private
page, the worklist reports that instead, and the curator removes the mention, because without the
brackets the private page's name would reach the box. These reports replace the two lint problems
about `index.md` lines. They start only once the generated subindexes exist, so that deploying the
code before the migration does not report all 398 pages.

Scripts also write four pages: `repos.md`, `repos-private.md`, `agent-todos.md` and `pr-digest.md`.
They rewrite the whole page, so their renderers write a fixed summary, and the worklist reports no
summary problems for these pages. The renderer of `pr-digest.md` is in the research-assistant repo
and still has to be changed. Until then, the indexes list that page with "(no summary yet)".

The wiki `search` tool also matches words in the summary and returns the summary with each hit, so
an agent can choose a page without opening it.

### The generator

A new module, `hermes_wiki/indexes.py`, has one pure function from a list of pages and the tag
descriptions to a `{path: text}` map. `hermes-wiki indexes --root <dir>` writes that map and
deletes `indexes/index-*.md` files that are no longer produced. Any other file in `indexes/` is an
ordinary page, so a page that an agent saves there by mistake is kept. The output has no date, so it changes
only when a page does. If `TAGS.md` is missing or no pages are found, the command exits with an
error and writes nothing.

### Where it runs

It runs in the droplet's 15-minute sync (`wiki-git-sync.sh`), because every change to the wiki
passes through there. `hermes-wiki-sync.sh` mounts the harness's `wiki/` directory into the
container, as the curator's worklist already does. Each run then:

1. Discards local edits to `index.md` and `indexes/index-*.md`, as it already does for `agent-todos.md`.
2. Commits the snapshot and rebases, as today.
3. Runs the generator, commits the result if it changed, and pushes.

If the generator fails, the sync still pushes the pages and then exits 1, so the existing Telegram
alert fires on the 4th failed run in a row. Steps 1 and 3 are skipped until the repo's `HEAD` has
an `indexes/index-*.md` file, so deploying the code before the migration cannot discard the current summaries.

An index can be up to 15 minutes behind the pages.

### Privacy

`export_public` stops filtering `index.md`. It runs the generator on the exported pages only, so a
private page cannot appear in the box's indexes or counts. We bump `FILTER_VERSION` so existing
exports are rebuilt.

The `indexes/index-*.md` files count as infrastructure pages, like `index.md`: search, read, the orphan
check and the box's context builder (`boxlib.py`, which keeps its own copy of the rule) skip them.

### Instructions to agents

We update `CONVENTIONS.md`, the curator prompt, the prompt of the cron job "Weekly posting
raw-materials collector", and the six active Hermes skills that mention `index.md`. They will all
say: write the page with a `summary`, and never edit an index.

## Migration and rollout

Old code treats a page with an unknown key as private. If we added summaries first, the box would
lose every public page and the repo registry on the laptop would treat every page as private. The
laptop's new code also writes a summary into `repos.md`, so the box has to be updated before the
laptop, or it would drop `repos.md`. The laptop in turn has to be updated before the migration,
because the old repo registry refuses to run when a page has no frontmatter, and the generated
subindexes have none. So the order is:

1. Merge. The droplet deploys itself within 15 minutes. Then deploy the box, and the laptop
   install (`~/.local/share/hermes-harness-wiki`) last. Check that the droplet and the box accept a
   page with a `summary` before touching the laptop.
2. On the laptop, run `hermes-wiki repos` and one `hermes-wiki todo` command, so that `repos.md`,
   `repos-private.md` and `agent-todos.md` get their summaries from their own renderers.
3. On the droplet, stop the sync timer, run one sync, run `hermes-wiki indexes --migrate` on the
   droplet's own working tree inside the sandbox container, run a second sync, and start the timer.
4. Update `CONVENTIONS.md`, the prompts and the skills. `CONVENTIONS.md` and the curator prompt are
   updated in the same sitting as step 3 and before the next curator run at 01:00 UTC, because the
   old texts do not allow the `summary` key, so that run could remove the new summaries.
5. Check the next sync, the box export, and the next curator run.

We migrate on the droplet because Hermes edits its working tree directly. The new `summary` line
goes right after `updated:` on 358 of the 398 pages, and Hermes changes that line whenever it edits
a page. If the migration arrived from the laptop, any page edited since the last sync would give a
rebase conflict and stop the sync. So would any new line in `index.md`. We reproduced both on
scratch clones on 2026-12-17.

`--migrate` copies each summary from `index.md` into its page, turns `[[links]]` in it into plain
text, and generates the indexes. It leaves a page that already has a summary as it is, and it skips
the four script-written pages. It checks everything first and aborts without writing if:

- an index entry has no page, or a page has neither an entry nor a summary;
- a page has two entries, or an entry has no text;
- a page's body or its private/public status would change;
- `TAGS.md` is missing or empty, because the generator would then fail after the pages were written;
- the summary of a public page links to a private page.

To undo it, we restore the last hand-written `index.md` and delete the generated files in one
commit, pushed from the laptop:

```
git checkout <migration commit>^ -- index.md
git ls-files -z indexes | LC_ALL=C grep -zxE 'indexes/index-[a-z0-9-]+\.md' | xargs -0 -r git rm -q --
```

The pattern is the generator's own rule for its file names. `git rm 'indexes/index-*.md'` would also
delete an ordinary page such as `indexes/index-My_Notes.md`.

The generator switches itself off at the droplet's next sync. The summaries can stay, because the
deployed code accepts them. Pages added since the migration need an index line by hand. Reverting
the migration commit does not work: it conflicts on `index.md` and the subindexes as soon as the
generator has committed one update.

## Tests

| Test | Mutation it catches |
|---|---|
| A page with two tags is in both subindexes; an untagged page is in `index-untagged` | listing only the first tag; dropping untagged pages |
| Every page is in at least one subindex, on the fixture wiki | a type or tag missing from the fixed order |
| A truncated `index.md` is rebuilt by one sync run (real git repos) | skipping the restore or generate step |
| Sync without `indexes/` leaves `index.md` unchanged | removing the gate |
| After the undo commit, a sync leaves the restored `index.md` alone | a gate that reads the working tree or a stale `HEAD` |
| A page saved as `indexes/foo.md` survives a sync | deleting everything in `indexes/` |
| A failing generator still pushes pages and exits 1 | failing before the push; hiding the error |
| Export of a wiki with a private page has no trace of its name, summary or count | generating from all pages |
| Migration keeps every body and private/public status; it aborts on an entry with no page | rewriting whole pages; skipping unmatched entries |
| Migration aborts when a public page's summary links to a private page, and writes nothing | dropping the check; writing before checking |
| A summary with quotes, `:` and `#` survives a write and a read | unquoted output |
| Running the generator twice gives the same files | a date or unstable order in the output |

## Numbers

All MEASURED on 2026-12-17 against hermes-wiki `4dbdeea`, with the harness's own page parser.

| Claim | Value |
|---|---|
| pages that need an entry | 398, of which 98 private and 25 untagged |
| pages tagged `coding` | 146 |
| summary length | median 119 characters, longest 448, 9 over 300 |
| summaries containing `:`, `#` or `"` | 263 |
| Hermes sessions since 2026-11-15 that touched the wiki / searched it / read `index.md` / read it without editing it | 153 / 119 / 95 / 15 |

## Left to the builder

The wording of the generated header and fixed summaries, and how `--migrate` reports its checks.
