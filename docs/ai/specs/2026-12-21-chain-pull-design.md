# chain deploys itself to tig-adi on merge: design

Non-authoritative working notes (docs/ai). Owner decisions from the 2026-12-21 conversation are
marked **(owner)**.

## Intent

Today chain reaches tig-adi only when the owner replies `deploy chain <sha>` to Hermes
(`box/verbs/deploy`, gated per commit since PR 14). Each merge to chain's `main` therefore needs a
second approval before the box runs it. The owner decided to drop that gate for chain: a merge to
`main` deploys itself to tig-adi **(owner)**, to cut redundant gates. Merging is already the owner's
approval of the commit.

## Current state (MEASURED 2026-12-21)

| fact | where |
|---|---|
| `deploy_chain` fetches `~/chain`, refuses unless the sha is `origin/main`, runs `make setup` and `make check`, goes back to the previous commit if either fails, writes `~/.local/share/chain-deployed.sha`, restarts chaind | `box/verbs/deploy` |
| the verb takes `~/.local/share/deploy.lock` non-blocking and refuses with "a deploy is already running" when it is held | `box/verbs/deploy`, end of file |
| a chaind restart leaves running stage processes alone (`KillMode=process`), and `recover` reattaches to a live one | `box/verbs/deploy` comment, chain `daemon.py` `_recover_run` |
| tig-adi's chain is at `47bedce`, `origin/main` at `d28db2c` | `~/.local/share/chain-deployed.sha` on tig-adi |
| `box/units/harness-pull.timer` exists (every 15 min at `*:2/15`) and is not enabled on tig-adi | `systemctl --user list-timers` on tig-adi |
| `box/install.sh` copies every unit and enables no timer | `box/install.sh:11`, `:48` |
| job watch reports failed timers on tig-adi without per-timer config: its state tracks timers its config never names | `~/.ra/jobs/state.json`, `~/.ra/config.json` on tig-adi |

## Approaches

| | approach | outcome |
|---|---|---|
| A | a `chain-pull` timer on tig-adi that runs the existing `deploy_chain` when `origin/main` moves. Deploys every merge, wherever it was made | **chosen (owner)** |
| B | chain's `_after_merge` deploys when a box run merges a chain PR | dropped: misses merges made on the laptop or by hand, and chaind would restart itself from inside its engine |

## Design

- New `box/chain-pull.sh` and `box/units/chain-pull.service` + `chain-pull.timer`, every 15 min at
  `*:7/15`, so it never starts in the same minute as `harness-pull`. The service sets
  `PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin`, like `harness-pull.service`, because `make
  setup` needs `uv`.
- Each tick:
  1. `git -C ~/chain fetch -q origin`; `want = origin/main`.
  2. If `want` equals `chain-deployed.sha`: exit 0.
  3. If `want` equals `~/.local/share/chain-pull-failed.sha`: log that it is skipped and exit 0.
     A failing commit is tried once, reported once, and tried again only when `main` moves.
  4. Otherwise pipe `{"target": "chain", "sha": "<want>"}` into `box/verbs/deploy`.
     - Exit 0: delete `chain-pull-failed.sha` if present; log the deployed sha.
     - Refused with "a deploy is already running": exit 0 without a failed stamp, so the next tick
       tries again.
     - Refused with "main is at ..., not the approved ...": `main` moved between this script's
       fetch and the verb's. Exit 0 without a failed stamp; the next tick deploys the new `main`.
     - Any other refusal: write `want` to `chain-pull-failed.sha`, print the refusal and exit 1.
       The failed unit is what job watch reports to the owner.
- The `deploy chain <sha>` reply to Hermes stays as it is, for rollback and redeploy by hand. A hand
  deploy writes the same stamp, so the timer sees nothing to do afterwards.
- Unchanged: hermes-harness and fleet stay gated on the box. The laptop's chaind keeps pulling after
  its own merges, with the owner restarting it.

## Tests (box/tests, against a temporary home and a stub verb)

- stamp equals `origin/main` → the verb is not called.
- stamp differs → the verb gets `{"target": "chain", "sha": <origin/main>}` on stdin.
- the verb refuses → `chain-pull-failed.sha` holds the sha and the script exits 1; the next run with
  the same `origin/main` does not call the verb and exits 0.
- `main` moves past a failed sha → the verb is called for the new sha.
- the verb refuses with "a deploy is already running" → no failed stamp, exit 0.
- `test_units.py`: the new unit files exist, and `install.sh` still enables no timer.

## Rollout

1. Merge to hermes-harness `master`. The droplet's `harness-pull` deploys it there, where nothing
   uses it.
2. Deploy it to the box with `deploy harness <sha>`, which is still gated.
3. `systemctl --user enable --now chain-pull.timer` on tig-adi as adi.
4. The first tick deploys `d28db2c` (todo a41bba). Check that `chain-deployed.sha` holds the new
   sha, `chaind` is active, and `chain status` still shows run
   `20261221-104224-experiment-loop` at its stage.

## Risks

- Any commit that reaches chain's `main` runs on the box within 15 minutes. chain is private, and
  only credentials of the owner's GitHub account can push to it (adi's gh login is that account). `make check` and the rollback still guard the
  restart.
- A change to chain's run-state format reaches runs already in flight. That was already true of the
  gated deploy.
- The box can get ahead of the laptop. A merge that changes the Telegram relay format makes the
  laptop refuse to relay (exit 3 or 4, chain relay design) until the laptop is updated. It does not
  misroute replies.

## Calls made by the designer

- 15-minute interval at `*:7/15`.
- A failed sha is tried once and reported once, through job watch.
- Scope is chain only; harness and fleet stay gated until the owner extends it.
