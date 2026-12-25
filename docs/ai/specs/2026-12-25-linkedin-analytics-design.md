# LinkedIn post analytics: design

Date: 2026-12-25. Status: draft, waiting for the owner's approval.

This repository is public. Post figures, follower counts, the owner's name and post text go only
in the private wiki. Test fixtures are synthetic.

## Why

The owner writes LinkedIn posts with help from Hermes, but we keep no record of how a post did, so
nothing we learn from one post reaches the next. We want the owner to see how each post performed,
and to measure which topics, openings and lengths do better.

## Goals

- The owner downloads LinkedIn's analytics export once a week and does nothing else to load it.
- The wiki has one page showing every known post with its results.
- Hermes sends a weekly Telegram summary: what changed, how each post did against the owner's usual
  post, and one thing to test next.
- Every comparison shows how many posts it rests on. We call something a pattern only when it
  passes the test below.

## Non-goals and anti-goals

- No scraping and no LinkedIn login on any machine. It risks the owner's account.
- No LinkedIn API. Access review accepts only registered organisations with commercial uses.
- No predicted scores for drafts. There is too little data.
- Hermes does not edit `content-strategy` from these results. It suggests, and the owner decides.
- We do not explain a single successful post as if the cause were known.

## Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| Laptop job picks the export up from `~/Downloads` | No weekly step after the download; needs the laptop to be on | **Picked by the owner** |
| Job on the Hermes server reads files sent on Telegram | Works with the laptop off; adds a step each week | Rejected |
| Publish through Buffer and read its metrics | Changes how the owner posts; probably covers only posts sent through it | Rejected |

## What the export contains

We read one real 7-day export on 2026-12-25. Every cell is a string. Dates are `M/D/YYYY`.

| Sheet | What we use |
|---|---|
| `DISCOVERY` | the export's date range (cell B1), impressions, members reached |
| `ENGAGEMENT` | impressions and engagements per day |
| `MOST RECENT POSTS` | per post: URL, publish date, type (`Text`, `Repost`, ...), impressions, in-network and out-of-network share, members reached, followers gained, profile viewers, reactions, comments, reposts, saves, sends, custom button engagements |
| `TOP POSTS` | two side-by-side tables, by engagements and by impressions, at most 50 posts |
| `FOLLOWERS` | total followers (the date is inside the label), new followers per day |
| `AUDIENCE DEMOGRAPHICS`, `CONTENT DEMOGRAPHICS` | category, value, percentage, including `< 1%` |

- `MOST RECENT POSTS` holds lifetime totals and `TOP POSTS` holds totals for the date range: one
  older post had about ten times more impressions in the first sheet than in the second. We store
  them as separate fields and never mix them.
- The engagement count equals reactions + comments + reposts + saves + sends for the one post we
  could check.
- The post ID in the URL gives the posting time: `id >> 22` is milliseconds since 1970. The date
  matched for all five posts in the file. LinkedIn does not document this, so when the decoded date
  is more than one day from the publish date we store no time.
- Not known yet: how many posts a 365-day export lists in `MOST RECENT POSTS`. The
  7-day export listed three posts there, one of them 25 days old, and two older posts only in
  `TOP POSTS`. A post seen only in `TOP POSTS` is shown with its total for the date range, labelled
  as such, and is left out of baselines and patterns.

## Two parts

**Part 1** is the pickup, the snapshots, the page, baselines, audience, post notes and the weekly
summary. **Part 2** is the "Patterns" comparisons. The smallest comparison needs 10 settled
originals, so we build part 2 when the snapshots hold 10. If the 365-day export already has them, we
build both together. Until then the page shows "n of 10 originals needed". Post notes are collected
from the start, so no tags are missing when part 2 begins.

## Design

```
LinkedIn export -> ~/Downloads -> laptop timer -> hermes-wiki linkedin ingest
    -> one commit to the private wiki: linkedin/snapshots-<year>.jsonl + linkedin/performance.md
    -> droplet's normal wiki sync -> weekly Hermes job -> Telegram summary
                                           |
                       linkedin/post-notes.md (topic, hook, text) -> next ingest
```

The laptop does all parsing and arithmetic. Hermes only reads the finished page, tags posts and
writes the summary, because its sandbox has neither an xlsx reader nor our wiki package.

### Files in the wiki

Each file has one intended writer. There is one snapshot file per year because the GitHub contents
API, which `GhTree.head` uses, does not return files over 1 MB.

| File | Writer | Contents |
|---|---|---|
| `linkedin/snapshots-<year>.jsonl` | laptop | one line per export, in the file for the year the export ends: file SHA-256, date range, account figures, per-post figures, demographics |
| `linkedin/performance.md` | laptop, regenerated on every ingest | the page the owner reads |
| `linkedin/post-notes.md` | Hermes and the owner | one section per post: topic, hook, draft page, posted text |

Both pages have `type: log` and the tags `[writing, people]`. The `people` tag makes them private,
so they are never exported to the coding box. The export copies only `.md` pages, so
the snapshot files stay out as well.

The droplet can edit any file in its wiki checkout, and its sync commits whatever changed. A local
edit to a laptop file could therefore conflict with an ingest and stop the whole wiki sync. We
prevent this in three places:

- `droplet/wiki-git-sync.sh` restores the snapshot files and `linkedin/performance.md` from HEAD
  before each snapshot commit, as it already does for `agent-todos.jsonl`.
- `worklist.py` leaves the two `linkedin/` pages out of the orphan and lint lists, so the nightly
  curator is not asked to merge or delete them.
- The curator prompt says never to edit, merge, move or delete anything under `linkedin/`.

A section of `post-notes.md`:

```
## <post id>
- url: <post url>
- topic: maths
- hook: claim
- draft: [[files/<draft page>]]

### Text
<the text as posted>
```

- Topics: `benchmarks`, `legibility`, `autoresearch`, `investing`, `self-improving`, `maths`,
  `career`, `other`. The first six follow the franchises in the `content-strategy` page.
- Hooks: `claim`, `question`, `story`, `result`, `announcement`, `other`.
- The script computes length and posting time. Nobody types them in.
- The parser reports an unknown topic, an unknown hook or a malformed section on the performance
  page and leaves that post out of the topic and hook comparisons. It never guesses.

### Laptop: `hermes-wiki linkedin ingest`

A new subcommand in `wiki/hermes_wiki/`, run hourly by a systemd user timer
(`hermes-wiki-linkedin.timer`, `Persistent=true`).

1. List `~/Downloads/AggregateAnalytics_*.xlsx`, including `(1)` copies. Skip files modified in the
   last 60 seconds, which may still be downloading.
2. Skip files whose SHA-256 is in the local state file or in this year's or last year's snapshot file.
3. Parse by sheet name and column header, never by position. If a required sheet or column is
   missing, or a number or date does not parse, reject the whole file, so a changed format cannot
   store wrong numbers.
4. Read the current wiki files through `todotree.GhTree`, add the snapshot, regenerate the page, and
   commit both in one commit. On a conflict, read again and retry, at most 5 times.
5. For a rejected file, add one todo item naming the file and the missing part, and record its hash
   so it is not reported again. `--retry-rejected` clears those hashes after a parser fix.

The job never moves, edits or deletes anything in `~/Downloads`. `--dry-run` prints the page and
writes nothing. `openpyxl` goes in an optional `linkedin` extra that `install-laptop.sh` installs,
because no other machine parses exports.

### The numbers

- **Settled figures.** Posts keep gaining impressions, so we compare posts only from 7 days after
  posting, using the first snapshot at or past that age. Younger posts show as "still growing". A
  first export can catch a post much later than 7 days, so the table shows the age used. If a post
  leaves the export before it settles, we show its last figures and age and leave it out of
  baselines and patterns.
- **Your usual post.** The median of up to 10 previous settled posts of the same kind. Originals and
  reposts are always separate. Below 5 previous posts we show the figures and write
  "not enough posts for a baseline (n of 5)".
- **Metrics.** Impressions (reach), engagements per 1,000 impressions, comments per 1,000
  impressions, and followers gained. The last three are not shown as ratios to the usual post when
  the usual value is 0.
- **Patterns (part 2).** For originals only, we compare log impressions between groups for topic, hook,
  length (under 600, 600 to 1,200, over 1,200 characters) and weekday or weekend. A comparison runs
  when the group and the remaining posts each have at least 5 settled posts. We use a permutation
  test on the difference of medians with a fixed seed, and correct with Holm's method over all
  comparisons in that run. Below 0.10 after correction we write "pattern". Otherwise we write
  "no clear difference". Both show the ratio of medians and both post counts.
- **Audience.** Viewers against followers, by seniority, job title and industry, showing the largest
  differences in percentage points. `< 1%` is shown as it is and not used in arithmetic.

### The page

```
# LinkedIn performance
Latest export: 19 to 25 Dec. Posts known: 12 (7 original, 5 reposts).

## This week
Impressions, members reached, new followers, each with the previous export beside it
when both cover the same number of days.

## Posts
| Posted | Post | Kind | Impressions | vs usual | Comments /1k | Followers | Age used |

## What seems to matter
hook=claim: 1.8x the impressions of other posts (6 vs 9 posts), no clear difference

## Who sees it
## Needs a note
Posts with no section in post-notes.md, and sections that did not parse.
```

(The figures in this sketch are made up.)

### Hermes: weekly job

One cron job, Mondays at 09:30. Its script `linkedin-weekly.py` prints the performance page and
today's date. It uses only the standard library, and reads the page through the `hermes-sandbox`
image as `wiki-worklist.py` does, because the wiki files are owned by root.

- When the latest export ends more than 7 days ago, or there is none, the message is one line asking
  for a new export.
- Otherwise Hermes copies the figures from the page without recalculating them, and suggests one
  thing to test in the next post, worded as a test and not a finding.
- For each post under "Needs a note", Hermes looks for its draft in the wiki. The owner often edits a
  draft before posting, so Hermes uses a draft's text only when it is under a heading that
  starts with `## Posted version`, in any capitalisation. One draft page has this heading today. The
  skill tells Hermes to add it whenever the owner says what was posted. Otherwise the message asks the owner to paste the text, and includes the post URL so that
  the reply makes sense by itself.
- A small skill, `linkedin-post-notes`, gives Hermes the format and the allowed topics and hooks, so
  a reply in ordinary chat is filed in the same way.

A new tag appears in the comparisons at the next ingest, up to a week later. This is acceptable
because a new post has not settled by then anyway.

The job is pinned to the model the other cron jobs use. We measure its cost from the first run and
state it per month before calling the rollout done.

## Testing

- Parser: synthetic workbooks for a good file, a missing column, reordered columns, an empty sheet,
  `< 1%`, and an unreadable date.
- Numbers: a post at 6 and at 7 days old; baselines at 4 and 5 posts; originals and reposts not
  mixed; a usual value of 0; a planted group difference that is reported as a pattern, and random
  groups that are not.
- Ingest: the same file twice makes one snapshot; a conflict is retried; a rejected file makes one
  todo item over two runs; `~/Downloads` is unchanged.
- Wiki protection: the sync discards a local edit to a snapshot file or the performance page and
  keeps one to `post-notes.md`; neither page is listed as an orphan.
- Privacy: both pages count as private under `schema.is_private`.
- Each new test is checked by breaking the code it covers.

## Rollout

1. Merge, then update the laptop's harness checkout and rerun `install-laptop.sh`.
2. Dry run on the real exports and compare the page with the spreadsheet by hand.
3. Ingest the 365-day export and the first weekly export, then turn on the timer.
4. Install the updated sync script, curator prompt, droplet script and skill, create the cron job, and run it once by hand.
5. Add a "LinkedIn analytics" section to `runbooks/content.md`.

## Calls made without asking the owner

Hourly pickup; Monday 09:30; 7 days to settle; 5 posts for a baseline; the 0.10 threshold; building the
pattern statistics second; the topic
and hook lists; keeping these pages off the coding box.

## Left to the builder

Module layout, the exact JSON field names, page wording, and how the todo item is worded.
