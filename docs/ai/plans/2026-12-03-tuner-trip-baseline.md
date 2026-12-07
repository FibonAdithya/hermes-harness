# Tuner trip baseline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `server_tripped` rolls a fix back only when its trial runs trip clearly more
often than the same group's own baseline, instead of on any single tripped run.

**Architecture:** `harm.py` gains a pure per-run detector `tripped()` and a pure rate
rule `trip_breach()`. `server_tripped` leaves the per-run `signals()` checks. `cycle.py`
builds, per run group, the trial and baseline trip lists and applies the rule in both
the trial path (`_harm_in_trial`) and the shadow path (`evaluate_shadows`).

**Tech Stack:** Python 3.11, pytest, uv (`cd tuner && uv run pytest -q`).

**Spec:** `docs/ai/specs/2026-12-03-tuner-trip-baseline-design.md`

## Global Constraints

- Rule constants (spec "The rule"): `TRIP_MIN = 2`, `TRIP_FACTOR = 2.0`, `TRIP_MARGIN = 0.1`, `TRIP_BASE_MIN_RUNS = 5`.
- Baseline window: `trial.BASELINE_DAYS` (28) days before `live_from` (trial) or `shadow.started_at` (shadow).
- The reason strings stay exactly `harm: server_tripped (early)` (trial) and `harm: server_tripped` (shadow). `SIGNALS` keeps its current tuple and order.
- The `error_rates` baseline used by `self_inflicted_errors` is unchanged (spec non-goal).
- Tests inject state through the ledger, db and FakeBridge. Never monkeypatch default arguments (a patched default once hit the live wiki).
- The repo is public. Tests use the existing synthetic fixtures only, never mail-derived text.
- Starting test count: 1053 passed (MEASURED 2026-12-03, `uv run pytest -q` at 7ba5bc2).

## Review Focus

1. **A `state.db` failure while reading baseline runs for the trip rule.** It must be logged as `harm check <id>: HistoryUnavailable: ...` and the cycle must continue, as the per-run checks do today. Covered by placing the trip call inside the existing `try` blocks (Task 2 Step 3), and pinned by Task 2 test `test_trip_rule_history_failure_is_logged`.
2. **A record that went live and was never decided (`decided_at is None`, still `trial`).** It counts as live from `live_from` onward when excluding baseline runs. Task 2 test 7 uses a decided record. Task 2 test `test_undecided_other_fix_still_excludes_its_runs` pins the `None` case.
3. **Zero-call runs and shadow runs in the baseline window** stay out of the baseline, as they do for `error_rates` today. This comes from reusing the same baseline-session filter (Task 2 Step 3). No new test: the existing filter is shared, not rewritten.
4. **A config/skill trial whose only tripped run is owned by a live job change.** It must still be skipped (existing `test_job_change_first_when_both_on_trial`). Task 2 keeps passing that test unmodified.
5. **The fix being judged appearing in its own exclusion test.** It is excluded by record id, never by target. Covered by Task 2 test 8 (exclusion keyed on kind and target of *other* records).

---

### Task 1: Trip detector and rate rule in `harm.py`

**Files:**
- Modify: `tuner/hermes_tuner/harm.py` (constants next to `SELF_ERR_*`; `_server_tripped` at line 101)
- Test: `tuner/tests/test_harm.py`

**Interfaces:**
- Produces:
  - `tripped(results: Iterable[tuple[str, str]]) -> bool`: today's `_server_tripped` logic over a run's `(tool name, result text)` pairs.
  - `trip_breach(baseline: Sequence[bool], trial: Sequence[bool]) -> bool`: the spec's rule.
  - `TRIP_MIN`, `TRIP_FACTOR`, `TRIP_MARGIN`, `TRIP_BASE_MIN_RUNS` module constants.
  - `CHECKS` and `signals()` are unchanged in this task (`_server_tripped` delegates to `tripped`), so the suite stays green. Task 2 removes the per-run check.

- [ ] **Step 1: Write the failing tests**

Add the same four cases as `test_server_tripped_needs_the_run_s_own_errors_first`, on
`tripped()`. Task 2 deletes the old test.

```python
def test_tripped_needs_the_run_s_own_errors_first():
    """Catches: firing on a plain outage, or on errors from another server."""
    other = "mcp__compute__run_task"
    assert not tripped(((GET, DOWN), (GET, OK)))
    assert not tripped(((other, WRAP(other, '{"error": "Error calling tool \'run_task\': x"}')), (GET, DOWN)))
    assert tripped(((GET, ARG_ERR), (GET, DOWN)))
    assert not tripped(((GET, DOWN), (GET, ARG_ERR)))
```

Rule tests (spec tests 1–5), one parametrized test:

```python
B = lambda trips, n: [True] * trips + [False] * (n - trips)

@pytest.mark.parametrize("baseline, trial, breach", [
    (B(1, 15), B(1, 2), False),   # 1: rate alone breaches (0.5 > 0.233); only TRIP_MIN stops it
    (B(0, 12), B(1, 1), True),    # 2: zero baseline, first trip
    (B(1, 3),  B(1, 1), True),    # 3: baseline under TRIP_BASE_MIN_RUNS -> first trip
    (B(1, 15), B(2, 3), True),    # 4a: 0.667 > 2*0.067+0.1
    (B(5, 15), B(2, 3), False),   # 4b: 0.667 < 2*0.333+0.1 = 0.767
    (B(0, 12), B(0, 4), False),   # 5: clean trial
    ([],       B(0, 0), False),   # 5: empty trial
    (B(1, 5),  B(1, 1), False),   # 6: exactly TRIP_BASE_MIN_RUNS runs is enough for the rate branch
])
def test_trip_breach(baseline, trial, breach):
    """Catches, by row: dropping TRIP_MIN (1); a zero baseline treated like a
    non-zero one (2); dropping TRIP_BASE_MIN_RUNS (3); a wrong factor or margin (4a/4b);
    firing on a clean or empty trial (5); `<=` for `<` in the TRIP_BASE_MIN_RUNS
    test (6)."""
    assert trip_breach(baseline, trial) is breach
```

Add one row that pins strictness: `(B(3, 10), B(7, 10), False)`. The trial rate 0.7 equals
2 × 0.3 + 0.1 exactly, so `>=` instead of `>` fails it.

Update the import line to bring in `tripped`, `trip_breach`.

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `cd tuner && uv run pytest tests/test_harm.py -q`
Expected: collection error (`ImportError: cannot import name 'tripped'`).

- [ ] **Step 3: Implement in `harm.py`**

- Move `_server_tripped`'s body into `tripped(results)`, iterating `results` directly. `_server_tripped(run, base)` becomes `return tripped(run.results)` for now.
- Add the four constants with a comment citing the spec's replay table (briefing baselines 1/15–2/15 against single-trip trials; `d4ec5691` 2/3 against 0/12 still breaches).
- `trip_breach`: no trips in `trial` → False. Zero baseline trips, or `len(baseline) < TRIP_BASE_MIN_RUNS` → True. Otherwise `trips >= TRIP_MIN and trips / len(trial) > TRIP_FACTOR * rate + TRIP_MARGIN`.
- Update the module docstring line about pure functions to mention the rule.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `cd tuner && uv run pytest tests/test_harm.py -q`
Expected: all pass.

Run: `cd tuner && uv run pytest -q`
Expected: all pass. Report the count.

- [ ] **Step 5: Commit**

```bash
git add tuner/hermes_tuner/harm.py tuner/tests/test_harm.py
git commit -m "feat(tuner): per-run trip detector and baseline rate rule for server_tripped"
```

---

### Task 2: Apply the trip rule per group in `cycle.py`

**Files:**
- Modify: `tuner/hermes_tuner/harm.py` (`_server_tripped`, `CHECKS`, `signals`)
- Modify: `tuner/hermes_tuner/cycle.py` (`_harm` at ~426, `_harm_in_trial` at ~691, shadow harm call at ~369)
- Modify: `runbooks/tuner.md:84`
- Test: `tuner/tests/test_harm.py` (registry tests at ~78-92, old trip test at ~126)
- Test: `tuner/tests/test_cycle.py` (new tests after `test_skill_trial_harm_leaves_an_owner_edit_alone`, ~line 3095)

**Interfaces:**
- Consumes: `harm.tripped(results) -> bool`, `harm.trip_breach(baseline, trial) -> bool` (Task 1).
- Produces in `harm.py`: `CHECKS` without a `"server_tripped"` key; `_server_tripped` deleted; `signals()` returns `[s for s in SIGNALS if s in CHECKS and CHECKS[s](run, base)]` (the `HARM_CHECKS` gate stays first), so it never returns `"server_tripped"`.
- Produces (private to `Cycle`):
  - `_baseline_sessions(self, rec: FixRecord, run: Session, before: float) -> list[Session]`: the sessions `_harm` already selects for `rates`, moved out unchanged: same group as `run`, with calls, not shadows, started in `[before - BASELINE_DAYS*DAY, before)`. `_harm` calls it for `rates`.
  - `_other_fix_live(self, s: Session, rec_id: str) -> bool`: True when a ledger record with `id != rec_id` and `live_from is not None` has `live_from < s.started_at` and (`decided_at is None` or `decided_at > s.started_at`), and is either in `GLOBAL_KINDS` or in `JOB_KINDS` with `target == s.job_id`.
  - `_trip_harm(self, rec: FixRecord, runs: list[Session], before: float) -> bool`: groups `runs` (job fix: one group; global fix: `_run_group`). For each group, `trial = [tripped(call_results(r.id)) for r in group]` and `baseline = [tripped(call_results(s.id)) for s in _baseline_sessions(rec, group[0], before) if not _other_fix_live(s, rec.id)]`. True if `trip_breach` holds for any group. Returns False when `not policy.HARM_CHECKS` (the switch `_harm` already honours; without it the trip rule would still roll back with harm checks off). Lets `HistoryUnavailable` propagate.

- [ ] **Step 1: Write the failing tests**

In `test_harm.py`: delete `test_server_tripped_needs_the_run_s_own_errors_first` (Task 1's
`tripped` test covers it), and update the two registry tests:

```python
# test_signals_on_the_incident_a_run: the expected list loses "server_tripped"
    == ["unknown_tool", "self_inflicted_errors"]
# and add: assert tripped(res)

def test_registry_keys_match_signals():
    """Catches: a per-run check for server_tripped left in (any trip rolls back again),
    a signal dropped from SIGNALS, or a changed order."""
    assert SIGNALS == ("unknown_tool", "server_tripped", "self_inflicted_errors", "run_failed")
    assert tuple(CHECKS) == ("unknown_tool", "self_inflicted_errors", "run_failed")

# test_upstream_errors_are_not_harm: signals() can no longer return server_tripped, so
# its "upstream_error counted in server_tripped" guard moves to the helper. Add:
    assert not tripped(res)
```

In `test_cycle.py`, shared helper:

```python
def flaky_triage(days, tripped_days):
    """triage_runs over `days`, with TRIPPED appended to the runs in `tripped_days`."""
    runs = triage_runs(days)
    for r in runs:
        if round((NOW - 3 * 3600 + 7 * 3600 - r["started_at"]) / DAY) in tripped_days:
            r["calls"] = r["calls"] + TRIPPED
    return runs
```

Tests. Each docstring states what it catches.

- **6 `test_global_trial_survives_a_trip_the_briefing_has_on_its_own`**: `config_trial(env, applied_days_ago=0)`; `build(env, flaky_triage(range(1, 11), {1, 2, 3}) + [later_run(TRIPPED, day=1)])`; `run_cycle(env, FakeBridge(jobs=jobs(), config={CFG_KEY: 0.7}), NOW + 2 * DAY)` → state `"trial"`. Catches: the cycle still rolling back on a single trip.
- **7 `test_baseline_leaves_out_runs_under_another_fix`**: as 6, plus `add_record` of a config record `"20261011-dddd0009"`, target `"other.key"`, state `"rolled_back"`, `live_from=NOW - 3.5 * DAY`, `decided_at=NOW - 0.5 * DAY` (covers days 1–3, leaving 7 clean runs) → `("rolled_back", "harm: server_tripped (early)")`. Catches: dropping the other-fix exclusion.
- **`test_undecided_other_fix_still_excludes_its_runs`**: as 7, but the other record is state `"trial"`, `applied_at=None` (so `judge_trials` skips it), `live_from=NOW - 3.5 * DAY`, `decided_at=None` → same rollback. Catches: `decided_at is None` treated as "not live".
- **8 `test_job_fix_baseline_leaves_out_runs_under_a_config_fix`**: `fix, bridge = job_prompt_trial(env)`; rebuild the db from `SETUP_SESSIONS[env.root]` with days 2–4 of its triage runs carrying `TRIPPED`, plus `later_run(TRIPPED, day=1)`; `add_record` a rolled-back config record with `live_from=NOW - 4 * DAY`, `decided_at=NOW - 1.5 * DAY` (covers days 2–4 at 07:00, not the shadow-day live run) → job fix `("rolled_back", "harm: server_tripped (early)")`. Without the exclusion the baseline is 3/28 (days 2–28 plus `shadow_setup`'s live run) and a single trip does not breach. Catches: excluding only job fixes on the same target.
- **9 `test_chat_trip_with_a_clean_chat_baseline_rolls_back`**: `config_trial(env, applied_days_ago=0)`; six clean chats `chat(NOW - d * DAY, [(GET, {"message_id": "m"}, "b")])` for d in 1..6 plus `chat(NOW + DAY, TRIPPED)` → `("rolled_back", "harm: server_tripped (early)")`. Catches: a zero baseline handled by the rate branch (TRIP_MIN would block it).
- **10 `test_shadow_trip_judged_against_the_job_baseline`**, parametrized `(tripped_days, state, reason)` over `(set(), "shadow_failed", "harm: server_tripped")` and `({2, 3, 4}, "trial", "")`: `shadow_setup(env, old_mod=..., new_mod=...` as in `passing_shadow`, `extra_calls=TRIPPED, base_runs=flaky_triage(range(2, 30), tripped_days))`; `run_cycle(env, FakeBridge(jobs=jobs()), NOW)`. Catches: the shadow path not calling the rule (first row) or still using the per-run check (second row).
- **`test_trip_rule_respects_harm_checks_switch`**: as 9, with `monkeypatch.setattr(policy, "HARM_CHECKS", False)` (a module attribute, as `test_harm_checks_switch_off` does; not a default argument) → state `"trial"`. Catches: `_trip_harm` ignoring `policy.HARM_CHECKS`.
- **`test_trip_rule_history_failure_is_logged`**: config trial; six clean baseline chats as in 9 plus the tripped `chat(NOW + DAY, TRIPPED)`, run at `NOW + 2 * DAY`. Patch `History.call_results` on the class, as `test_history_failure_in_shadow_harm_check_is_logged_and_the_cycle_continues` does, with a per-id read counter: the trial chat's reads always succeed; a baseline chat's **first** read succeeds (the per-run `_harm` reads it once for `rates`) and every later read raises `HistoryUnavailable("database is locked")`. So the per-run pass completes and the failure happens inside `_trip_harm`. Expect: the record still `"trial"`, an error starting `f"harm check {fix.id}: HistoryUnavailable"`, and **no** error starting `"judge_trials:"`. Catches: the trip call placed outside the `try` (then `Cycle._step` catches it and logs `judge_trials: unexpected HistoryUnavailable`, with no `harm check` line). If the builder finds something reads the baseline chats before `judge_trials`, raise on reads after the per-run pass's read instead, and say so in the report. Note: the plan's earlier version (raise on every baseline read) did not discriminate. The per-run pass raised first, so `_trip_harm` was never reached, and `_step` swallowed the moved-out call.

- [ ] **Step 2: Run the new tests and confirm which fail**

Run: `cd tuner && uv run pytest tests/test_harm.py tests/test_cycle.py -q -k "trip or baseline_leaves or undecided or clean_chat_baseline or registry or upstream"`
Expected FAIL before the code change: 6, 10's `{2,3,4}` row, the registry test, the HARM_CHECKS test and the history test. In the last two, the per-run check still rolls the chat back. Expected PASS already (the per-run check fires on them, and rollback is what they expect; they guard the new code against the Step 5 mutations): 7, 8, 9, the undecided test, 10's first row, the upstream test. Record the actual split.

- [ ] **Step 3: Implement in `cycle.py`**

- `harm.py`: delete `_server_tripped`, drop its `CHECKS` entry, and change `signals()` per the Interfaces block.
- Extract `_baseline_sessions` from `_harm`. `_harm`'s `rates` becomes `tuple(harm.error_rate(self.history.call_results(s.id)) for s in self._baseline_sessions(rec, run, before))`, with the same behaviour as before.
- Add `_other_fix_live` and `_trip_harm` per the Interfaces block.
- `_harm_in_trial`: inside the existing `try`, after the per-run loop returns nothing, `if self._trip_harm(rec, runs, rec.live_from): return "server_tripped"`. The global-fix `runs` are already filtered by `_owned_by_job_change` at the top of the method. Use that filtered list.
- Shadow path (~369): inside the existing `try`, after `sig = self._harm(...)` gives None, `if self._trip_harm(rec, [shadow], shadow.started_at): sig = "server_tripped"`.
- Update the `_harm_in_trial` docstring with one sentence: server_tripped is judged per group against the baseline (`harm.trip_breach`), after the per-run signals.
- `runbooks/tuner.md:84`: "`server_tripped`: calls to an MCP server failed with tool errors, then the server was reported unreachable, and the change's runs did so clearly more often than the same group's runs in the 28 days before it went live (runs under other live changes left out). In a group with no such trips before, one is enough."

- [ ] **Step 4: Run the full suite**

Run: `cd tuner && uv run pytest -q > /tmp/tuner-tests.log 2>&1; tail -3 /tmp/tuner-tests.log`
Expected: all pass. Report the exact count from the log against 1053 at the start.

- [ ] **Step 5: Commit** (before the mutation check: Step 6 restores files with `git checkout`, which would otherwise discard this task's uncommitted work)

```bash
git status --short   # only harm.py, cycle.py, test_harm.py, test_cycle.py, runbooks/tuner.md
git add tuner/hermes_tuner/harm.py tuner/hermes_tuner/cycle.py tuner/tests/test_harm.py tuner/tests/test_cycle.py runbooks/tuner.md
git commit -m "feat(tuner): judge server_tripped per group against the run group's baseline"
```

- [ ] **Step 6: Mutation check (the new tests must catch these)**

Apply each, run the named test, confirm FAIL, then restore with `git checkout -- <file>`.
After the last one, `git status --short` must be empty:

| mutation | test that must fail |
|---|---|
| `trip_breach`: delete the `trips >= TRIP_MIN` clause | `test_trip_breach[row 1]` |
| `trip_breach`: `>` → `>=` | `test_trip_breach` strictness row |
| `_other_fix_live` always returns False | test 7 and test 8 |
| `_other_fix_live`: `decided_at is None` → returns False | `test_undecided_other_fix_still_excludes_its_runs` |
| `_other_fix_live`: drop the `GLOBAL_KINDS` branch | test 8 |
| shadow path: remove the `_trip_harm` call | test 10 first row |
| `_harm_in_trial`: move the `_trip_harm` call outside the `try` | `test_trip_rule_history_failure_is_logged` |
| `CHECKS`: put `"server_tripped": lambda r, b: tripped(r.results)` back | `test_registry_keys_match_signals`, test 6 |
| `_trip_harm`: delete the `HARM_CHECKS` gate | `test_trip_rule_respects_harm_checks_switch` |
| `trip_breach`: `len(baseline) < TRIP_BASE_MIN_RUNS` → `<=` | `test_trip_breach` row 6 |

---

## After both tasks (orchestrator)

- Dry run on hermes-vm against a scratch copy of the branch (as for PR #39: `~/tuner-scratch-tb`, `.venv/bin/python -m hermes_tuner run --dry-run`). Expect no `rollback` planned for the current ledger. Paste the `planned` list.
- Put the per-run replay in the PR body as a known limit of this change.
  MEASURED 2026-12-03 on hermes-vm (box `ee89a64`), with a scratch script running
  `harm.signals` on each tripped run against that group's 28 days before the run:
  `self_inflicted_errors` also fires on 3 of the 9 tripped briefing runs (11-04, 11-10,
  11-23; e.g. 11-23 has 4 tool errors in 39 calls, rate 0.103 against a limit of 0.099).
  A trial with one of those runs in its window is still rolled back early, as
  `self_inflicted_errors`. That signal is out of scope (spec non-goals), so the spec's
  "keeps going" column applies to `server_tripped` alone.
- Open the PR with the spec's replay table and the claim table. Follow the review-pr loop.
