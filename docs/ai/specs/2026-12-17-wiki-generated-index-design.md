# Generated wiki indexes

Status: waiting for the owner's approval.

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
`[[links]]`. The worklist reports a page whose summary is missing or longer than 300 characters,
and the curator fixes it. These reports replace the two lint problems about `index.md` lines.

`repos.md`, `repos-private.md` and `agent-todos.md` are generated too, so their renderers write a
fixed summary.

The wiki `search` tool also matches words in the summary and returns the summary with each hit, so
an agent can choose a page without opening it.

### The generator

A new module, `hermes_wiki/indexes.py`, has one pure function from a list of pages and the tag
descriptions to a `{path: text}` map. `hermes-wiki indexes --root <dir>` writes that map and
deletes files in `indexes/` that are no longer produced. The output has no date, so it changes
only when a page does. If `TAGS.md` is missing or no pages are found, the command exits with an
error and writes nothing.

### Where it runs

It runs in the droplet's 15-minute sync (`wiki-git-sync.sh`), because every change to the wiki
passes through there. `hermes-wiki-sync.sh` mounts the harness's `wiki/` directory into the
container, as the curator's worklist already does. Each run then:

1. Discards local edits to `index.md` and `indexes/`, as it already does for `agent-todos.md`.
2. Commits the snapshot and rebases, as today.
3. Runs the generator, commits the result if it changed, and pushes.

If the generator fails, the sync still pushes the pages and then exits 1, so the existing Telegram
alert fires on the 4th failed run in a row. Steps 1 and 3 are skipped until `indexes/` exists in
the repo, so deploying the code before the migration cannot discard the current summaries.

An index can be up to 15 minutes behind the pages.

### Privacy

`export_public` stops filtering `index.md`. It runs the generator on the exported pages only, so a
private page cannot appear in the box's indexes or counts. We bump `FILTER_VERSION` so existing
exports are rebuilt.

Files under `indexes/` count as infrastructure pages, like `index.md`: search, read, the orphan
check and the box's context builder (`boxlib.py`, which keeps its own copy of the rule) skip them.

### Instructions to agents

We update `CONVENTIONS.md`, the curator prompt, the prompt of the cron job "Weekly posting
raw-materials collector", and the six active Hermes skills that mention `index.md`. They will all
say: write the page with a `summary`, and never edit an index.

## Migration and rollout

Old code treats a page with an unknown key as private. If we added summaries first, the box would
lose every public page and the repo registry on the laptop would treat every page as private. So
the order is:

1. Merge, then deploy to the droplet, the box and the laptop install
   (`~/.local/share/hermes-harness-wiki`). Check that each one accepts a page with a `summary`.
2. Just after a sync, run `hermes-wiki indexes --migrate` on the laptop. It copies each summary
   from `index.md` into its page and generates the indexes, for one commit. It aborts without
   writing if any entry has no page or any page has no entry, if a page's body would change, or if
   a page's private/public status would change.
3. Update `CONVENTIONS.md`, the prompts and the skills.
4. Check the next sync, the box export, and the next curator run.

To undo it, revert the migration commit. The old `index.md` comes back and the generator switches
itself off.

## Tests

| Test | Mutation it catches |
|---|---|
| A page with two tags is in both subindexes; an untagged page is in `index-untagged` | listing only the first tag; dropping untagged pages |
| Every page is in at least one subindex, on the fixture wiki | a type or tag missing from the fixed order |
| A truncated `index.md` is rebuilt by one sync run (real git repos) | skipping the restore or generate step |
| Sync without `indexes/` leaves `index.md` unchanged | removing the gate |
| A failing generator still pushes pages and exits 1 | failing before the push; hiding the error |
| Export of a wiki with a private page has no trace of its name, summary or count | generating from all pages |
| Migration keeps every body and private/public status; it aborts on an entry with no page | rewriting whole pages; skipping unmatched entries |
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
