# Tuner: judge `server_tripped` against the group's own baseline

Status: design, 2026-12-03. Size: small change (`tuner/hermes_tuner/harm.py`,
`tuner/hermes_tuner/cycle.py`, tests).

## Why

Every config trial since drafting resumed on 2026-11-17 has been rolled back with
`harm: server_tripped (early)`. Most of those rollbacks blame the trial for a failure
the morning briefing has on its own.

`harm._server_tripped` fires on any run in which an MCP server returned a tool error and
was then reported unreachable. It has no baseline. A config or skill fix is judged on
every chat and editable-job run for 7 days (`policy.GLOBAL_TRIAL_DAYS`), and one
tripped run ends the trial.

The morning briefing (`3bc4e11d29b1`) trips on its own. It sometimes sends three
`get_gmail_message_content` calls with `page_size` and no `page_offset`, the server
rejects all three, and Hermes's breaker marks `google` unreachable. Fixing the briefing
is a separate item (todo `4e3d53`). This change makes the tuner stop blaming its trials
for it.

## Evidence (all MEASURED 2026-12-03 on hermes-vm, box at `fe8f5b0`)

Replay of `harm._server_tripped` over `~/.hermes/state.db` with the deployed code.
Scripts were session scratch, not kept.

| claim | value | source |
|---|---|---|
| global runs with calls, 10-01..12-03 | 198 | replay |
| tripped runs | 9, all job `3bc4e11d29b1`, all server `google` | replay |
| chat / calendar-sync trips | 0 | replay |
| briefing runs 11-01..12-03 with no tuner fix live | 13, of which 2 tripped (11-14, 11-24) | replay + ledger windows |
| briefing runs with some fix live | 20, of which 7 tripped | same |
| config trials rolled back `server_tripped` | 4 of 4 since 11-09 (plus composed tool `0f7b3bc8`) | ledger |

Rule B (below) replayed on past trials, 28-day baseline, runs under another live fix
left out of the baseline, checked after each trial run as nightly cycles would:

| fix | briefing baseline (excl. other fixes) | trial | today | rule B |
|---|---|---|---|---|
| `20261029-d4ec5691` config | 0/12 | 2/3 | rolled back | rolls back |
| `20261103-23272612` job_prompt | 0/10 | 1/3 | rolled back (`unknown_tool`) | rolls back |
| `20261117-9702a22c` config | 1/15 | 1/4 | rolled back | keeps going |
| `20261121-0f7b3bc8` composed_tool | 1/14 | 1/2 | rolled back | keeps going |
| `20261125-f50f0554` config | 2/15 | 1/3 | rolled back | keeps going |
| `20261128-36287b4d` config | 2/13 | 1/5 | rolled back | keeps going |

"Keeps going" means the early harm check doesn't end it. The cost verdict and the other
harm signals still apply.

## Goals

- A trip in a group that already trips without the fix doesn't, by itself, roll the fix
  back.
- A fix that makes a group trip clearly more often is still rolled back early.
- A trip in a group that doesn't trip on its own (chat, calendar sync today) still rolls
  back on the first trip, as now.

## Non-goals

- Fixing the briefing's malformed calls (todo `4e3d53`).
- Changing `unknown_tool`, `self_inflicted_errors` or `run_failed`, or the
  `error_rates` baseline used by `self_inflicted_errors`.
- Re-running the four rolled-back config candidates. Their ledger records stay as they
  are. Whether the drafter retries them follows from the existing backoff rules.

## Approaches considered

- **A. Fire only in groups with a zero baseline.** Smallest change, but a fix that makes
  the briefing trip much more often would never be caught early.
- **B. Compare trial trip rate with baseline trip rate, per group. Chosen by the owner.**
  The only option that still catches a fix making an already-flaky group worse. It has
  the same shape as `trial.reread_breach`.
- **C. Excuse error texts already seen in the baseline.** Can't catch a known failure
  getting more frequent, and breaks when Hermes rewords an error.

## Design

### The rule (pure, in `harm.py`)

For one run group, with `b` = baseline runs (tripped yes/no) and `t` = trial runs so far:

- `t` has no trips: no breach.
- Baseline rate is 0, or `b` has fewer than `TRIP_BASE_MIN_RUNS = 5` runs: breach on the
  first trial trip (today's behaviour).
- Otherwise: breach when trips in `t` >= `TRIP_MIN = 2` **and**
  `trips(t) / len(t) > TRIP_FACTOR (2.0) × rate(b) + TRIP_MARGIN (0.1)`.

The constants live next to the existing `SELF_ERR_*` constants. Their comment cites the
replay table above.

The per-run "did this run trip" test stays as it is today (tool error on a server, then
that server unreachable). It moves out of the per-run `signals()` checks and becomes a
helper that both the rule and the cycle call. The name `server_tripped` stays in
`SIGNALS` and in rollback reasons (`harm: server_tripped (early)`, `harm:
server_tripped` for shadows), because `backoff` and the drafting prompt key on
`harm_server_tripped`.

### Groups and runs (in `cycle.py`)

- **Groups** are the ones `_harm` already uses. Job fix: the target job's runs. Config or
  skill fix: `_run_group` (all chats are one group, each editable job is its own).
- **Trial runs** are the runs `_harm_in_trial` already judges: `_trial_runs(rec)`, and
  for a global fix, minus runs owned by a live job change (`_owned_by_job_change`).
- **Baseline runs:** same group, with tool calls, not shadows, started in the
  `trial.BASELINE_DAYS` (28) days before `live_from`. New: also leave out runs that
  started while **another** fix that could be blamed for them was live, meaning a config
  or skill fix, or a job fix on the run's job, with `live_from < started_at` and
  (`decided_at` is None or `decided_at > started_at`). The fix being judged is never
  "another" fix. This is the same time test `_owned_by_job_change` uses, extended to
  global fixes.
- **Shadows:** the shadow path judges one shadow run (`trial = [shadow]`, baseline before
  `shadow.started_at`). A single shadow trip fails the shadow only in a group with a zero
  or short baseline.

The trip rule runs after the per-run signals in `_harm_in_trial`, so a run that also
shows `unknown_tool` or `run_failed` keeps reporting that reason first. When a group
breaches, the fix is rolled back with `harm: server_tripped (early)`, as today.

### Calls (my call, builder may restructure)

Per-run trip results for baseline runs are computed from `history.call_results`, the
same cost as today's `error_rates` baseline. No caching is needed at current volumes
(about 200 global runs in two months).

## Tests the plan must include

Each one names the mutation it catches:

1. Rule: baseline 1/15, trial 1/2 → no breach. The rate alone would breach
   (0.5 > 2 × 0.067 + 0.1 = 0.233), so only `TRIP_MIN` stops it. Catches dropping the
   `TRIP_MIN` check.
2. Rule: baseline 0/12, trial 1/1 → breach. Catches treating a zero baseline like a
   non-zero one.
3. Rule: baseline 1/3 (fewer than 5 runs), trial 1/1 → breach. Catches dropping
   `TRIP_BASE_MIN_RUNS`.
4. Rule: baseline 1/15, trial 2/3 → breach; baseline 5/15, trial 2/3 → no breach
   (0.667 vs 2 × 0.333 + 0.1 = 0.767). Catches a wrong factor or margin, or `>=` for `>`.
5. Rule: trial with zero trips and a zero baseline → no breach. Catches firing on an
   empty or clean trial.
6. Cycle: config trial where the briefing group has 3 tripped baseline runs out of 10 and
   the trial has 1 tripped briefing run → stays `trial`. Catches the cycle still calling
   the per-run check.
7. Cycle: same, but the 3 baseline trips all happened while another config fix was live
   → baseline counts 0 trips out of the remaining runs (≥5), and the trial trip rolls it
   back. Catches dropping the other-fix exclusion.
8. Cycle: a job fix on the briefing whose baseline trips all happened while a config fix
   was live → those runs are left out, and the first trial trip rolls it back. Catches
   excluding only job fixes on the same target and forgetting global fixes.
9. Cycle: a chat trip under a config trial with a clean chat baseline → rolled back
   `harm: server_tripped (early)`. Catches a regression in today's behaviour for clean
   groups.
10. Shadow: a briefing shadow that trips with a baseline of 3/10 is not failed for harm.
    The same shadow with a clean baseline is failed `harm: server_tripped`.

Existing tests that assert `server_tripped` from a single run with an empty `Baseline()`
(`tests/test_harm.py:126-133`, `tests/test_cycle.py` around `TRIPPED`) are rewritten to
go through the new rule. Their intent (a run's own error must come before the
unreachable message) is kept as a test of the per-run helper.

## Left to the builder

- Exact function names and where the per-group counting lives (`harm.py` keeps the pure
  rule; `cycle.py` builds the lists).
- Whether `_harm` grows a parameter or the trip rule gets its own method.
- Runbook: update the `server_tripped` line in `runbooks/tuner.md` to say it is judged
  against the group's baseline.
