"""One daily tuner run (spec 4, 6), held under a lock on `root/.lock`.

Order: resolve the model's price list -> clean up shadows -> evaluate shadows ->
judge trials -> apply approved proposals -> budget check -> detect -> draft /
validate / shadow / apply / propose -> restart if allowed -> weekly line.

Without a price list (lookup failed and no cached list at most PRICING_MAX_AGE_S
old) the run still cleans up, checks shadow quality, applies approved proposals,
rolls back trials past their deadline or whose own tool or reducer fails (early
rollback), restarts and writes the weekly line (with
"pricing unavailable"); it skips drafting and cost-based trial verdicts.

`now` is a parameter; nothing here reads the clock. A BridgeError in any step is
recorded in the report and the cycle moves on; the ledger guarantees nothing is
left half-applied. A dry run makes no mutating bridge call (no drafting either)
and writes nothing under `root`; it lists what it would do in `planned`.

Besides the ledger, `root/cycle_state.json` holds {"pending_restart": bool,
"restart_times": [epoch, ... last 28 days], "weekly_written": "YYYY-Www",
"weekly_written_at": epoch, "pricing": Pricing.to_dict() of the last successful lookup
(fetched_at = that run's now),
"errors": [{"at": epoch, "error": str}]} (errors from the last 28 days; each failure
is logged once and the weekly line counts the log).
"""
from __future__ import annotations

import fcntl
import json
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

from . import harm, policy, prompt_block, trial
from .bridge import Bridge, BridgeError
from .budget import DAY, JOB_KINDS, weekly_line
from .cycle_draft import GLOBAL_KINDS, DraftSteps
from .fingerprint import CopyIndex
from .history import History, HistoryUnavailable
from .ledger import (ACTIVE_STATES, APPLIED_STATES, BASE_KEY, FixRecord, Ledger, _tool_files,
                     apply, atomic_write, is_shadow_tool, remove_reducer, rollback)
from .measure import priced_cost
from .model import Fix, Pricing, Session
from .proposals import apply_approved, approved, dropped
from .restart import restart_allowed

__all__ = ["CycleConfig", "CycleReport", "run_cycle", "weekly_line"]

HISTORY_DAYS = 35          # detection window (28) plus a week of margin
SHADOW_GRACE_S = 2 * DAY   # a shadow that has not run 2 days after run_at failed
NO_LIVE_RUN_S = 3 * DAY    # a shadow with no live run to compare 3 days after run_at failed
ERROR_KEEP_S = 28 * DAY
RESTART_KEEP_S = 28 * DAY
STATE_FILE = "cycle_state.json"
REDUCER_EVENTS_DIR = "reducer_events"   # the plugin's hook logs each reduction here
NEVER_REDUCED = "shadow never reduced a result"
HEARTBEAT_FILE = "plugin_heartbeat.json"   # written by the plugin at register()
PLUGIN_NAME = "hermes-tuner"


def _global_run(s: Session) -> bool:
    """A run a config or skill fix is judged on: a chat session or an editable job's run."""
    return s.source == "telegram" or s.job_id in policy.EDITABLE_JOBS


def _run_group(s: Session) -> str:
    """The group whose runs set a global fix's harm baseline: all chats are one group,
    each job is its own."""
    return "chat" if s.source == "telegram" else s.job_id or ""


@dataclass(frozen=True)
class CycleConfig:
    root: Path
    db: Path
    broker_state: Path
    skills_root: Path
    dry_run: bool = False


@dataclass
class CycleReport:
    applied: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    rolled_back: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    proposed: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    spend_usd: float = 0.0
    shadowed: list[str] = field(default_factory=list)
    planned: list[str] = field(default_factory=list)   # dry run: what would happen
    budget: str = ""
    weekly: str = ""
    restarted: bool = False
    skipped: str = ""
    dry_run: bool = False
    pricing: dict | None = None   # the price list this run used (Pricing.to_dict)
    parked: int = 0               # candidates not drafted until their inputs change (backoff)


def run_cycle(cfg: CycleConfig, bridge: Bridge, now: float,
              clock: Callable[[], float] | None = None,
              run_program: Callable[..., str] | None = None,
              replay_argv: Callable[[str], list[str]] | None = None) -> CycleReport:
    """`now` anchors the run's decisions. `clock` reads the time again where a step
    depends on the time it actually happens (the restart, after drafting that can
    take many minutes); it defaults to `now`. `run_program` (relay.run_program's
    signature) and `replay_argv` (container name -> runner argv) run the composed-tool
    replay; None means the plugin's relay in Docker."""
    report = CycleReport(dry_run=cfg.dry_run)
    replay = {"run_program": run_program, "replay_argv": replay_argv}
    if cfg.dry_run:
        _Cycle(cfg, bridge, now, report, clock, **replay).run()
        return report
    root = Path(cfg.root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(root / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            report.skipped = "already running"
            return report
        _Cycle(cfg, bridge, now, report, clock, **replay).run()
    finally:
        os.close(fd)  # releases the lock
    return report


class _Cycle(DraftSteps):
    def __init__(self, cfg: CycleConfig, bridge: Bridge, now: float, report: CycleReport,
                 clock: Callable[[], float] | None = None,
                 run_program: Callable[..., str] | None = None,
                 replay_argv: Callable[[str], list[str]] | None = None):
        self.cfg, self.bridge, self.now, self.report = cfg, bridge, now, report
        self.run_program, self.replay_argv = run_program, replay_argv
        self.clock = clock if clock is not None else (lambda: now)
        self.root = Path(cfg.root)
        self.dry = cfg.dry_run
        self.restart_wanted = False
        self.history: History | None = None
        self.sessions: list[Session] = []
        self._copy_index: CopyIndex | None = None
        self._config_settings: dict | None = None
        self._plugin_ok: bool | None = None
        self.pricing: Pricing | None = None
        self._registered: frozenset[str] | None = None
        self._jobs_cache: list[dict] | BridgeError | None = None
        self.registered_ok: bool | None = None

    # --- plumbing -----------------------------------------------------------------

    def err(self, msg: str) -> None:
        self.report.errors.append(msg)

    def _registered_tools(self) -> frozenset[str]:
        """Registered native and MCP tool names, one bridge call per cycle. Empty on a
        BridgeError or a malformed result (logged once); registered_ok says which."""
        if self._registered is None:
            try:
                got = self.bridge.registered_tools()
                self._registered = frozenset(got["native"]) | frozenset(got["mcp"])
                self.registered_ok = True
            except BridgeError as exc:
                self.err(f"registered_tools: {exc}")
                self._registered, self.registered_ok = frozenset(), False
            except (KeyError, TypeError) as exc:
                self.err(f"registered_tools: malformed result: {type(exc).__name__}")
                self._registered, self.registered_ok = frozenset(), False
        return self._registered

    def plan(self, msg: str) -> None:
        self.report.planned.append(msg)

    def _load_state(self) -> dict:
        try:
            data = json.loads((self.root / STATE_FILE).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            self.err(f"{STATE_FILE} unreadable: {exc}")
            return {}
        return data if isinstance(data, dict) else {}

    def _save_state(self) -> None:
        if self.dry:
            return
        atomic_write(self.root / STATE_FILE,
                     json.dumps(self.state, indent=2, sort_keys=True).encode("utf-8"))

    def _shadow_entries(self) -> dict:
        try:
            return trial._read_entries(self.root)
        except (OSError, ValueError) as exc:
            self.err(f"{trial.SHADOW_FILE} unreadable: {exc}")
            return {}

    def _close(self, rec: FixRecord, state: str, reason: str) -> None:
        rec.state, rec.reason = state, reason  # type: ignore[assignment]
        self.ledger.save()

    def plugin_loaded(self) -> bool:
        """True when Hermes's config enables the tuner plugin AND the plugin's
        heartbeat is at or after the last recorded gateway restart (if any), i.e.
        the running gateway loaded it. Checked once per cycle, before the restart
        step; shadows and composed tools are unsafe without the guard (F4)."""
        if self._plugin_ok is None:
            self._plugin_ok = self._check_plugin()
        return self._plugin_ok

    def _check_plugin(self) -> bool:
        try:
            enabled = self.bridge.config_get("plugins.enabled")
        except BridgeError:
            return False
        if not isinstance(enabled, list) or PLUGIN_NAME not in enabled:
            return False
        try:
            beat = json.loads((self.root / HEARTBEAT_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        t = beat.get("registered_at") if isinstance(beat, dict) else None
        if not isinstance(t, (int, float)) or isinstance(t, bool):
            return False
        restarts = self._restart_times()
        return not restarts or t >= max(restarts)

    def _global_active(self) -> bool:
        return any(r.kind in GLOBAL_KINDS and r.state in ACTIVE_STATES
                   for r in self.ledger.records)

    # --- the run ---------------------------------------------------------------------

    def run(self) -> None:
        try:
            self.ledger = Ledger.load(self.root)
        except (OSError, ValueError, TypeError) as exc:
            self.err(f"ledger unreadable, nothing done: {exc}")
            return
        self.state = self._load_state()
        self._step("pricing", self.resolve_pricing)
        self._step("cleanup", self.cleanup)
        self.entries = self._shadow_entries()
        self.shadow_ids = set(self.entries)
        try:
            self.history = History.open(self.cfg.db)
            self.sessions = self.history.sessions(self._history_since())
        except HistoryUnavailable as exc:
            self.err(f"state.db unavailable, run skipped: {exc}")
            self._finish_errors()
            self._save_state()
            return
        for name, step in (("evaluate_shadows", self.evaluate_shadows),
                           ("judge_trials", self.judge_trials),
                           ("approved_proposals", self.approved_proposals),
                           ("draft_fixes", self.draft_fixes),
                           ("restart", self.restart)):
            self._step(name, step)
        self._finish_errors()
        self._step("weekly", self.weekly)
        self._save_state()

    def _step(self, name: str, fn) -> None:
        """Run one step; an unexpected exception is logged (report and cycle_state
        errors) and the cycle goes on to the next step and the weekly line. Every
        state change a step makes is saved as it is made, so nothing is half-done."""
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            self.err(f"{name}: unexpected {type(exc).__name__}: {exc}")

    def _history_since(self) -> float:
        """The detection window, widened only for records still being judged: a
        trial reaches back to the 28 days before its applied_at, a shadow_pending fix
        its shadow and live runs (whose go-live stores baseline_runs from the 28 days
        before it). Kept and applied records carry their baseline_runs, so they never
        widen it; a trial ends within TRIAL_DEADLINE_DAYS, so the window is bounded."""
        since = self.now - HISTORY_DAYS * DAY
        for r in self.ledger.records:
            if r.state == "trial" and r.applied_at is not None:
                since = min(since, r.applied_at - 28 * DAY)
            elif r.state == "shadow_pending":
                since = min(since, r.created_at - DAY)
        return since

    def _finish_errors(self) -> None:
        if self.dry:
            return
        log = [e for e in self.state.get("errors", []) if isinstance(e, dict)
               and isinstance(e.get("at"), (int, float)) and self.now - e["at"] < ERROR_KEEP_S]
        log += [{"at": self.now, "error": m[:500]} for m in self.report.errors]
        self.state["errors"] = log

    # 0. pricing ------------------------------------------------------------------------

    def resolve_pricing(self) -> None:
        """The model's price list for this run: the bridge's lookup (stored in
        cycle_state with fetched_at = now), else the stored list if fetched at most
        PRICING_MAX_AGE_S ago, else none ("no model pricing")."""
        try:
            self.pricing = replace(Pricing.from_dict(self.bridge.pricing()), fetched_at=self.now)
            self.state["pricing"] = self.pricing.to_dict()
        except (BridgeError, ValueError) as exc:
            cached = self._cached_pricing()
            if cached is not None:
                self.pricing = cached
                day = datetime.fromtimestamp(cached.fetched_at, timezone.utc).strftime("%Y-%m-%d")
                self.err(f"pricing lookup failed; using cached list from {day}: {exc}")
            else:
                self.err(f"pricing lookup failed: {exc}")
        if self.pricing is None:
            self.err("no model pricing")
        else:
            self.report.pricing = self.pricing.to_dict()

    def _cached_pricing(self) -> Pricing | None:
        try:
            cached = Pricing.from_dict(self.state.get("pricing"))
        except ValueError:
            return None
        return cached if self.now - cached.fetched_at <= policy.PRICING_MAX_AGE_S else None

    # 1. cleanup ------------------------------------------------------------------------

    def cleanup(self) -> None:
        if self.dry:
            return
        try:
            trial.cleanup_shadows(self.bridge, self.root, self.now)
        except (BridgeError, OSError, ValueError) as exc:
            self.err(f"cleanup_shadows: {type(exc).__name__}: {exc}")

    # 2. shadows ------------------------------------------------------------------------

    def evaluate_shadows(self) -> None:
        by_start = sorted(self.sessions, key=lambda s: (s.started_at, s.id))
        for rec in [r for r in self.ledger.records if r.state == "shadow_pending"]:
            if rec.kind not in JOB_KINDS:
                continue
            mine = [(sid, e) for sid, e in self.entries.items()
                    if isinstance(e, dict) and e.get("fix_id") == rec.id]
            if not mine:
                if self.now - rec.created_at > SHADOW_GRACE_S:
                    self._shadow_failed(rec, "shadow did not run")
                continue
            shadow_id, entry = max(mine, key=lambda x: x[1].get("created_at") or 0)
            live = entry.get("live_job_id")
            shadow = next((s for s in by_start if s.job_id == shadow_id), None)
            if shadow is None:
                run_at = trial._epoch(entry.get("run_at"))
                if run_at is None or self.now - run_at > SHADOW_GRACE_S:
                    self._shadow_failed(rec, "shadow did not run")
                continue
            if rec.needs_restart and not self._restarted_between(
                    trial._epoch(entry.get("scheduled_at")), shadow.started_at):
                self._shadow_failed(rec, "shadow ran before restart")
                continue
            if not shadow.calls:
                self._shadow_failed(rec, "shadow run made no tool calls")
                continue
            reason = self._tool_check(rec, shadow)
            if reason is not None:
                self._shadow_failed(rec, reason)
                continue
            try:
                sig = self._harm(rec, shadow, before=shadow.started_at)
                if sig is None and self._trip_harm(rec, [shadow], shadow.started_at):
                    sig = "server_tripped"
            except HistoryUnavailable as exc:
                self.err(f"harm check {rec.id}: {type(exc).__name__}: {exc}")
                sig = None
            if sig is not None:
                self._shadow_failed(rec, f"harm: {sig}")
                continue
            old = next((s for s in by_start if s.job_id == live and s.calls
                        and s.started_at > shadow.started_at), None)
            if old is None:
                run_at = trial._epoch(entry.get("run_at"))
                if run_at is not None and self.now - run_at > NO_LIVE_RUN_S:
                    self._shadow_failed(rec, "no live run to compare")
                continue  # wait for the live run to compare with
            verdict = self._compare(live, shadow, old)
            if verdict is None:
                self._shadow_failed(rec, f"no quality check for job {live}")
            elif not verdict.ok:
                self._shadow_failed(rec, verdict.reason or (
                    f"shadow disagreed: agreement {verdict.agreement:.2f}, "
                    f"{len(verdict.flips)} flips"))
            else:
                self._go_live(rec)

    def _restart_times(self) -> list[float]:
        times = self.state.get("restart_times")
        return [t for t in times if isinstance(t, (int, float)) and not isinstance(t, bool)] \
            if isinstance(times, list) else []

    def _restarted_between(self, scheduled_at: float | None, shadow_start: float) -> bool:
        """True when a gateway restart r satisfies scheduled_at <= r <= shadow_start. The
        tool dir is written at scheduling (step 7) and the restart step (8) runs later in
        the same cycle with the same `now`, so r == scheduled_at means the restart loaded
        the tool; the lock keeps two cycles from sharing a `now`. An unknown scheduling
        time fails closed."""
        if scheduled_at is None:
            return False
        return any(scheduled_at <= r <= shadow_start for r in self._restart_times())

    def _tool_check(self, rec: FixRecord, shadow: Session) -> str | None:
        """trial.tool_check on the shadow's calls: a composed_tool fix's own tool was
        called and never failed, and no composed tool that is neither live nor the fix's
        own served the shadow."""
        own = None
        try:
            fix = self.ledger.fix(rec.id)
        except (OSError, ValueError, TypeError) as exc:
            return f"fix unreadable: {type(exc).__name__}"
        if fix.kind == "reducer" and not self._reduced_in(fix.id, shadow):
            return NEVER_REDUCED
        if fix.kind == "composed_tool":
            files = self._shadow_tool(fix)
            if files is None:
                return "fix has no valid composed tool"
            own = files[0]["name"]
        return trial.tool_check(self.history.call_results(shadow.id), own, self._live_tools())

    def _harm(self, rec: FixRecord, run: Session, before: float, status: str | None = None,
              delivery_failed: bool = False, outage: bool = False) -> str | None:
        """The first harm signal for `run` of fix `rec` (a job, config or skill fix), or
        None. The baseline is runs (not shadows) that started in the BASELINE_DAYS before
        `before`: the target job's own for a job fix; for a config or skill fix, the runs
        in the same group as `run` (all chats, or one job). Lets HistoryUnavailable
        propagate."""
        if not policy.HARM_CHECKS or rec.kind not in JOB_KINDS | GLOBAL_KINDS:
            return None
        rates = tuple(harm.error_rate(self.history.call_results(s.id))
                      for s in self._baseline_sessions(rec, run, before))
        try:
            payload = self.ledger.fix(rec.id).payload
        except (OSError, ValueError, TypeError):
            payload = None
        leaves: list[str] = []

        def walk(v: object) -> None:
            # A spliced prompt (P2) is the owner's text plus the tuner notes block; only
            # the block is the fix's. A prompt without the block (recorded before P2) is
            # wholly tuner-written.
            if isinstance(v, str):
                block = prompt_block.block_text(v)
                leaves.append(v if block is None else block)
            elif isinstance(v, dict):
                for k, x in v.items():
                    if k != BASE_KEY:
                        walk(x)
            elif isinstance(v, (list, tuple)):
                for x in v:
                    walk(x)

        walk(payload)
        evidence = harm.RunEvidence(
            results=tuple(self.history.call_results(run.id)), status=status,
            delivery_failed=delivery_failed, fix_kind=rec.kind,
            tools=self._live_tools() | self._registered_tools(), fix_text="\n".join(leaves))
        found = harm.signals(evidence, harm.Baseline(error_rates=rates, outage=outage))
        return found[0] if found else None

    def _baseline_sessions(self, rec: FixRecord, run: Session, before: float
                           ) -> list[Session]:
        """The harm baseline for `run` of fix `rec`: runs (not shadows) with tool calls
        that started in the BASELINE_DAYS before `before`; the target job's own for a job
        fix; for a config or skill fix, the runs in the same group as `run` (all chats,
        or one job)."""
        low = before - trial.BASELINE_DAYS * DAY
        if rec.kind in JOB_KINDS:
            def same(s: Session) -> bool:
                return s.job_id == rec.target
        else:
            group = _run_group(run)

            def same(s: Session) -> bool:
                return _global_run(s) and _run_group(s) == group
        return [s for s in self.sessions
                if same(s) and s.calls and s.job_id not in self.shadow_ids
                and low <= s.started_at < before]

    def _other_fix_live(self, s: Session, rec_id: str) -> bool:
        """True when a fix other than `rec_id` that could be blamed for run `s` was live
        when it started and not decided before it: a config or skill fix, or a job fix on
        the run's job. Judged on the run's time, as _owned_by_job_change is."""
        return any(r.id != rec_id and r.live_from is not None
                   and r.live_from < s.started_at
                   and (r.decided_at is None or r.decided_at > s.started_at)
                   and (r.kind in GLOBAL_KINDS
                        or (r.kind in JOB_KINDS and r.target == s.job_id))
                   for r in self.ledger.records)

    def _trip_harm(self, rec: FixRecord, runs: list[Session], before: float) -> bool:
        """server_tripped, judged per run group: True when some group's `runs` trip
        clearly more often than its baseline (harm.trip_breach). The baseline is
        _baseline_sessions before `before`, less runs another live fix could be blamed
        for. A job fix's runs are one group; a config or skill fix's are grouped by
        _run_group. Lets HistoryUnavailable propagate."""
        if not policy.HARM_CHECKS or not runs:
            return False
        groups: dict[str, list[Session]] = {}
        for r in runs:
            groups.setdefault("" if rec.kind in JOB_KINDS else _run_group(r), []).append(r)
        for group in groups.values():
            trial_trips = [harm.tripped(self.history.call_results(r.id)) for r in group]
            if not any(trial_trips):
                continue
            base = [harm.tripped(self.history.call_results(s.id))
                    for s in self._baseline_sessions(rec, group[0], before)
                    if not self._other_fix_live(s, rec.id)]
            if harm.trip_breach(base, trial_trips):
                return True
        return False

    def _reduced_in(self, fix_id: str, shadow: Session) -> bool:
        """True when the plugin logged a reduction (a line with "after") by fix
        `fix_id` in the shadow run or one of its compression continuations: the hook
        logs the agent's current session id. Malformed lines are skipped."""
        path = self.root / REDUCER_EVENTS_DIR / f"{fix_id}.jsonl"
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return False
        chain = set(self.history.chain_ids(shadow.id))
        for line in lines:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and "after" in e and e.get("session_id") in chain:
                return True
        return False

    def _live_tools(self) -> frozenset[str]:
        """Names of the composed tools of applied, trial and kept fixes."""
        names = set()
        for r in self.ledger.records:
            if r.kind != "composed_tool" or r.state not in APPLIED_STATES:
                continue
            try:
                files = self._shadow_tool(self.ledger.fix(r.id))
            except (OSError, ValueError, TypeError):
                continue
            if files is not None:
                names.add(files[0]["name"])
        return frozenset(names)

    def _compare(self, live: object, shadow: Session, old: Session):
        rule = policy.EDITABLE_JOBS.get(live) if isinstance(live, str) else None
        if rule is None:
            return None
        h = self.history
        intents = trial.read_intents(self.root, h.chain_ids(shadow.id))
        old_calls, new_calls = h.calls_with_args(old.id), h.calls_with_args(shadow.id)
        if rule == "triage":
            return trial.compare_triage(trial.triage_decisions(old_calls, []),
                                        trial.triage_decisions(new_calls, intents))
        if rule == "calendar":
            return trial.compare_calendar(trial.calendar_events(old_calls, []),
                                          trial.calendar_events(new_calls, intents))
        return None

    def _shadow_failed(self, rec: FixRecord, reason: str) -> None:
        if self.dry:
            self.plan(f"shadow_failed {rec.id}: {reason}")
            return
        self._remove_shadow_tool(rec)
        self._close(rec, "shadow_failed", reason)
        self.report.rejected.append(rec.id)

    def _shadow_tool(self, fix: Fix) -> tuple[dict, str] | None:
        if fix.kind != "composed_tool":
            return None
        try:
            return _tool_files(fix.payload)
        except ValueError:
            return None

    def _remove_shadow_tool(self, rec: FixRecord) -> None:
        """Remove the shadow-only tool dir written for a composed_tool shadow, if it
        is still exactly ours, or a reducer fix's shadow file (named by its fix id)."""
        if rec.kind == "reducer":
            try:
                remove_reducer(self.root, rec.id)
            except (OSError, ValueError) as exc:
                self.err(f"remove reducer {rec.id}: {type(exc).__name__}")
            return
        try:
            fix = self.ledger.fix(rec.id)
        except (OSError, ValueError, TypeError):
            return
        files = self._shadow_tool(fix)
        if files is None:
            return
        tools = self.root / "tools"
        if is_shadow_tool(tools, fix.payload, fix.id):
            shutil.rmtree(tools / files[0]["name"], ignore_errors=True)

    def _owner_changed_job(self, fix: Fix) -> bool | None:
        """True when the live job's prompt or toolsets differ from the `_base` recorded
        at scheduling (the owner edited it since); None when it cannot be read."""
        base = fix.payload.get(BASE_KEY) if isinstance(fix.payload, dict) else None
        if not isinstance(base, dict):
            return False  # recorded before _base existed
        try:
            live = self.bridge.get_job(fix.target)
        except BridgeError as exc:
            self.err(f"get_job {fix.target}: {exc}")
            return None
        if live is None:
            return False  # apply reports the missing job
        return any(live.get(k) != base.get(k) for k in ("prompt", "enabled_toolsets"))

    def _go_live(self, rec: FixRecord) -> None:
        if self.dry:
            self.plan(f"apply {rec.id}")
            return
        fix = self.ledger.fix(rec.id)
        if fix.kind in ("composed_tool", "reducer") and not self.plugin_loaded():
            self.err(f"plugin not loaded; {rec.id} not applied")
            return  # stays shadow_pending; retried next cycle
        changed = self._owner_changed_job(fix)
        if changed is None:
            return
        if changed:
            self._remove_shadow_tool(rec)
            self._close(rec, "owner_changed",
                        "owner changed the job after drafting; not applied")
            return
        try:  # apply rewrites a shadow-only tool dir without the flag
            out = apply(fix, self.ledger, self.bridge, self.root, self.now,
                        skills_root=self.cfg.skills_root)
        except ValueError as exc:
            self._remove_shadow_tool(rec)
            self._close(rec, "rejected", f"apply refused: {exc}")
            self.report.rejected.append(rec.id)
            return
        self._went_live(out)

    def _went_live(self, rec: FixRecord) -> None:
        """Store the runs the trial will be judged against (token breakdowns, priced
        at judgement time under the then-current list); baseline_cost is the display
        value under this run's list (None without one or with no runs)."""
        if rec.state != "trial":
            self.err(f"apply {rec.id}: {rec.reason}")
            return
        if rec.kind in JOB_KINDS or rec.kind in GLOBAL_KINDS:
            keep = ((lambda s: s.job_id == rec.target) if rec.kind in JOB_KINDS
                    else _global_run)
            rec.baseline_runs = trial.baseline_runs(self.sessions, rec.applied_at, keep)
            rec.baseline_cost = (trial.baseline_medians(rec.baseline_runs, self.pricing)[0]
                                 if self.pricing is not None and rec.baseline_runs else None)
            self.ledger.save()
        self.report.applied.append(rec.id)
        self.restart_wanted |= rec.needs_restart

    # 3. trials -------------------------------------------------------------------------

    def judge_trials(self) -> None:
        # An apply that failed after a write left its change possibly live: retry the revert.
        for rec in [r for r in self.ledger.records if r.state == "rollback_pending"]:
            self._rollback(rec, "apply failed after a write; reverted")
        for rec in [r for r in self.ledger.records if r.state == "trial"]:
            if rec.applied_at is None:
                continue
            verdict = "continue"
            if rec.kind not in JOB_KINDS and rec.kind not in GLOBAL_KINDS:
                continue
            runs = self._trial_runs(rec)
            if rec.live_from is not None and rec.trial_runs != len(runs) and not self.dry:
                rec.trial_runs = len(runs)
                self.ledger.save()
            if rec.live_from is not None and rec.kind in JOB_KINDS | GLOBAL_KINDS:
                sig = self._harm_in_trial(rec, runs)
                if sig is not None:
                    self._rollback(rec, f"harm: {sig} (early)", runs)
                    continue
            if rec.live_from is not None and rec.kind in JOB_KINDS:
                failures, calls, worse = self._early_failures(rec, runs)
                if failures >= trial.EARLY_FAIL_MIN or (
                        calls > 0 and failures / calls >= trial.EARLY_FAIL_SHARE):
                    self._rollback(rec, f"trial: {failures} failures in {calls} calls (early)",
                                   runs)
                    continue
                if worse is not None:
                    self._rollback(rec, f"trial: re-reads {worse[0]:.2f} per run vs "
                                        f"baseline {worse[1]:.2f} (early)", runs)
                    continue
            if rec.live_from is None or self.pricing is None:
                pass  # waiting for the restart (spec 4.7), or no price list: deadline only
            elif rec.kind in JOB_KINDS:
                # baseline: stored runs before applied_at; trial runs: after it went live
                verdict = trial.trial_verdict(
                    rec, trial.trial_stats(self.sessions, rec.target, rec.live_from,
                                           self.pricing), self.pricing)
            elif self.now - rec.live_from >= policy.GLOBAL_TRIAL_DAYS * DAY:
                verdict = self._global_verdict(rec, rec.live_from)
            start = rec.live_from if rec.live_from is not None else rec.applied_at
            if verdict == "keep":
                self._keep(rec, runs)
            elif verdict == "rollback":
                self._rollback(rec, runs=runs)
            elif self.now - start >= policy.TRIAL_DEADLINE_DAYS * DAY:
                self._rollback(rec, f"no verdict in {policy.TRIAL_DEADLINE_DAYS} days")

    def _trial_runs(self, rec: FixRecord) -> list[Session]:
        """The runs a trial is judged on: since live_from, with at least one tool call
        (zero-call runs are outages), not shadow runs; for a job fix the job's runs,
        for a config or skill fix chat sessions and editable-job runs. [] before
        live_from."""
        if rec.live_from is None:
            return []
        keep = ((lambda s: s.job_id == rec.target) if rec.kind in JOB_KINDS else _global_run)
        return [s for s in self.sessions if s.started_at > rec.live_from and s.calls
                and s.job_id not in self.shadow_ids and keep(s)]

    def _job_list(self) -> list[dict]:
        """The bridge's job list, one call per cycle. A BridgeError is cached and
        re-raised so each caller can log it against its own record."""
        if self._jobs_cache is None:
            try:
                self._jobs_cache = [j for j in self.bridge.list_jobs() if isinstance(j, dict)]
            except BridgeError as exc:
                self._jobs_cache = exc
        if isinstance(self._jobs_cache, BridgeError):
            raise self._jobs_cache
        return self._jobs_cache

    def _harm_in_trial(self, rec: FixRecord, runs: list[Session]) -> str | None:
        """The first harm signal over a fix's trial `runs` (oldest first), or None. For a
        config or skill fix, runs owned by a live job change are skipped first: that
        change is blamed for them (_owned_by_job_change).
        Job status (from list_jobs, not get_job) applies only to a job's newest run in
        `runs` (a job fix: its target's; a config or skill fix: each editable job's own),
        and only once the job has run since that run started and no later run of the job
        (one with no tool calls, left out of `runs`) could have set it. Outage means a
        job in error outside the change's own jobs (its target; for a config or skill
        fix, every editable job). server_tripped is judged after the per-run signals, per
        run group against the group's baseline (harm.trip_breach). A bridge or state.db
        failure is logged and leaves the signals that need no bridge, or none."""
        if rec.kind in GLOBAL_KINDS:
            runs = [r for r in runs if not self._owned_by_job_change(r)]
        if not runs or rec.live_from is None:
            return None
        jobs: list[dict] = []
        try:
            jobs = self._job_list()
        except BridgeError as exc:
            self.err(f"harm status {rec.id}: {exc}")
        by_id = {j.get("id"): j for j in jobs}
        is_global = rec.kind in GLOBAL_KINDS
        # Jobs a change on trial may be blamed for: its own target, or any editable job.
        own = set(policy.EDITABLE_JOBS) if is_global else {rec.target}
        newest: dict[str, Session] = {}
        for r in runs:
            if r.job_id in own and (r.job_id not in newest
                                    or r.started_at >= newest[r.job_id].started_at):
                newest[r.job_id] = r
        try:
            for run in runs:
                status, delivery_failed = None, False
                jid = run.job_id if is_global else rec.target
                mine = by_id.get(jid) if jid in own else None
                if mine is not None and (newest.get(jid) is run if is_global
                                         else run is runs[-1]):
                    ran = trial._epoch(mine.get("last_run_at"))
                    if ran is not None and ran >= run.started_at \
                            and not self._ran_again(jid, run.started_at, ran):
                        status = mine.get("last_status")
                        delivery_failed = bool(mine.get("last_delivery_error"))
                outage = any(
                    j.get("id") not in own and j.get("last_status") == "error"
                    and (t := trial._epoch(j.get("last_run_at"))) is not None
                    and abs(t - run.started_at) <= harm.OUTAGE_WINDOW_S for j in jobs)
                sig = self._harm(rec, run, rec.live_from, status, delivery_failed, outage)
                if sig is not None:
                    return sig
            if self._trip_harm(rec, runs, rec.live_from):
                return "server_tripped"
        except HistoryUnavailable as exc:
            self.err(f"harm check {rec.id}: {type(exc).__name__}: {exc}")
        return None

    def _owned_by_job_change(self, run: Session) -> bool:
        """True when a job change on the run's job was live when the run started and was
        not decided before it: that change is blamed for the run, not a global one.
        Judged on the run's time, never on the change's current state."""
        return any(j.kind in JOB_KINDS and j.target == run.job_id
                   and j.live_from is not None and j.live_from < run.started_at
                   and (j.decided_at is None or j.decided_at > run.started_at)
                   for j in self.ledger.records)

    def _ran_again(self, job_id: str, after: float, until: float) -> bool:
        """True when a session of job `job_id` (a live job, so never a shadow), with or
        without tool calls, started in (after, until]: the job's last status may be that
        run's."""
        return any(s.job_id == job_id and after < s.started_at <= until
                   for s in self.sessions)

    def _early_failures(self, rec: FixRecord, runs: list[Session]
                        ) -> tuple[int, int, tuple[float, float] | None]:
        """trial.early_failures for a job fix's trial `runs`, plus a reducer's
        trial.reread_breach (None for other kinds). A fix that cannot be read has
        nothing to count: (0, 0, None). So does a state.db read that fails (locked past
        its timeout): logged, and the record's verdict and deadline still run."""
        if rec.kind not in ("composed_tool", "reducer"):
            return 0, 0, None
        try:
            return self._count_early_failures(rec, runs)
        except HistoryUnavailable as exc:
            self.err(f"early check {rec.id}: {type(exc).__name__}: {exc}")
            return 0, 0, None

    def _count_early_failures(self, rec: FixRecord, runs: list[Session]
                              ) -> tuple[int, int, tuple[float, float] | None]:
        try:
            fix = self.ledger.fix(rec.id)
        except (OSError, ValueError, TypeError):
            return 0, 0, None
        if fix.kind == "composed_tool":
            files = self._shadow_tool(fix)
            if files is None:
                return 0, 0, None
            own = files[0]["name"]
            texts = [t for s in runs for name, t in self.history.call_results(s.id)
                     if name == own]
            return (*trial.early_failures(fix.kind, texts, 0), None)
        tool = fix.payload.get("tool") if isinstance(fix.payload, dict) else None
        if not isinstance(tool, str):
            return 0, 0, None
        errors, reduced = self._reducer_events(fix.id, runs)
        start = rec.live_from - trial.BASELINE_DAYS * DAY
        before = [s for s in self.sessions if start <= s.started_at < rec.live_from
                  and s.job_id == rec.target and s.calls and s.job_id not in self.shadow_ids]
        worse = trial.reread_breach([trial.rereads(s, tool) for s in runs],
                                    [trial.rereads(s, tool) for s in before])
        return (*trial.early_failures(fix.kind, [], errors, reduced=reduced), worse)

    def _reducer_events(self, fix_id: str, runs: list[Session]) -> tuple[int, int]:
        """(error lines, reduction lines) the plugin logged for fix `fix_id` in `runs`
        or their compression continuations. A missing or unreadable file is (0, 0);
        malformed lines are skipped."""
        path = self.root / REDUCER_EVENTS_DIR / f"{fix_id}.jsonl"
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return 0, 0
        ids = {i for s in runs for i in self.history.chain_ids(s.id)}
        errors = reduced = 0
        for line in lines:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if not isinstance(e, dict) or e.get("session_id") not in ids:
                continue
            if "error" in e:
                errors += 1
            elif "after" in e:
                reduced += 1
        return errors, reduced

    def _measured_saving(self, rec: FixRecord, runs: list[Session]) -> float | None:
        """Median priced cost of the stored baseline runs minus that of the trial
        `runs`, both at this run's list; None without a list or with either side empty."""
        if self.pricing is None or not rec.baseline_runs or not runs:
            return None
        base, _prompt = trial.baseline_medians(rec.baseline_runs, self.pricing)
        return base - median(priced_cost(s, self.pricing) for s in runs)

    def _global_verdict(self, rec: FixRecord, live_from: float) -> str:
        """keep only if the median priced_cost over chat sessions and editable-job runs
        since live_from is strictly below the median of the record's baseline_runs
        (the same runs from the 28 days before applied_at, stored at go-live), both
        priced with this run's list (prompt tokens when both medians are 0). No
        baseline_runs (an older record): continue until the deadline."""
        if rec.baseline_runs is None:
            return "continue"
        after = [s for s in self.sessions if s.started_at > live_from and s.calls
                 and _global_run(s)]
        if not after or not rec.baseline_runs:
            return "rollback"
        ca = median(priced_cost(s, self.pricing) for s in after)
        cb, prompt_before = trial.baseline_medians(rec.baseline_runs, self.pricing)
        if ca == 0 and cb == 0:
            better = median(s.prompt_tokens for s in after) < prompt_before
        else:
            better = ca < cb
        return "keep" if better else "rollback"

    def _keep(self, rec: FixRecord, runs: list[Session] | None = None) -> None:
        if self.dry:
            self.plan(f"keep {rec.id}")
            return
        rec.decided_at = self.now
        rec.measured_saving_per_run = self._measured_saving(rec, runs or [])
        self._close(rec, "kept", "trial: cheaper than baseline")
        self.report.kept.append(rec.id)

    def _rollback(self, rec: FixRecord, reason: str = "trial: not cheaper than baseline",
                  runs: list[Session] | None = None) -> None:
        """Roll back `rec`. With the trial `runs` (a verdict or an early rollback) the
        measured saving is recorded; without them (a deadline, a retried revert) not."""
        if self.dry:
            self.plan(f"rollback {rec.id}")
            return
        try:
            out = rollback(rec, self.ledger, self.bridge, self.root, self.now,
                           skills_root=self.cfg.skills_root)
        except (ValueError, OSError, KeyError) as exc:
            self.err(f"rollback {rec.id}: {type(exc).__name__}: {exc}")
            return
        if out.state not in ("rolled_back", "owner_changed"):  # failed: retried next run
            self.err(f"rollback {rec.id}: {out.reason}")
            return
        out.decided_at = self.now
        if runs is not None:
            out.measured_saving_per_run = self._measured_saving(out, runs)
        if out.state == "rolled_back":
            out.reason = reason
            self.restart_wanted |= out.needs_restart
        self.ledger.save()
        if out.state == "rolled_back":
            jobs = self._jobs_cache if isinstance(self._jobs_cache, list) else []
            name = next((j.get("name") for j in jobs if j.get("id") == rec.target
                         and isinstance(j.get("name"), str)), rec.target)
            note = f"tuner rolled back {rec.id} ({name}): {out.reason}\n"
            try:
                atomic_write(self.root / "outbox" / f"rollback-{rec.id}.txt",
                             note.encode("utf-8"))
            except OSError as exc:
                self.err(f"rollback notice {rec.id}: {type(exc).__name__}: {exc}")
        self.report.rolled_back.append(rec.id)

    # 4. proposals ----------------------------------------------------------------------

    def approved_proposals(self) -> None:
        cfg = self.cfg
        for doc in approved(self.root, cfg.broker_state):
            pid = doc.get("id")
            rec = self.ledger.get(pid)
            if rec is not None and rec.state not in ("proposed", "approved", "bridge_error"):
                continue
            if self.dry:
                self.plan(f"apply proposal {pid}")
                continue
            try:
                out = apply_approved(pid, self.bridge, self.ledger, self.root,
                                     cfg.broker_state, self.now)
            except (ValueError, OSError) as exc:
                self.err(f"proposal {pid}: {exc}")
                continue
            if out is None:
                continue
            if out.state == "applied" and out.applied_at == self.now:
                self.report.applied.append(pid)
                self.restart_wanted |= out.needs_restart
            elif out.state == "bridge_error":
                self.err(f"proposal {pid}: {out.reason}")
        for doc in dropped(self.root, cfg.broker_state):
            rec = self.ledger.get(doc.get("id"))
            if rec is not None and rec.state == "proposed":
                if self.dry:
                    self.plan(f"drop proposal {rec.id}")
                else:
                    self._close(rec, "dropped", "owner dropped the proposal")

    # 8. restart --------------------------------------------------------------------------

    def restart(self) -> None:
        if not (self.restart_wanted or self.state.get("pending_restart")):
            return
        if self.dry:
            self.plan("restart gateway when the window allows")
            return
        self.state["pending_restart"] = True
        try:
            next_runs = []
            for j in self.bridge.list_jobs():
                if isinstance(j, dict) and j.get("enabled", True):
                    t = trial._epoch(j.get("next_run_at"))
                    if t is not None:
                        next_runs.append(t)
            last = self.history.last_activity()
            at = self.clock()  # drafting may have taken many minutes since self.now
            if restart_allowed(datetime.fromtimestamp(at, timezone.utc), last, next_runs):
                self.bridge.restart_gateway()
                self.state["pending_restart"] = False
                self.state["restart_times"] = [
                    t for t in self._restart_times() if at - t < RESTART_KEEP_S] + [at]
                self.report.restarted = True
                for r in self.ledger.records:
                    if r.state in APPLIED_STATES and r.needs_restart and r.live_from is None:
                        r.live_from = at
                self.ledger.save()
        except (BridgeError, HistoryUnavailable) as exc:
            self.err(f"restart: {type(exc).__name__}: {exc}")

    # 9. weekly line ----------------------------------------------------------------------

    def weekly(self) -> None:
        iso = datetime.fromtimestamp(self.now, timezone.utc).isocalendar()
        tag = f"{iso.year}-W{iso.week:02d}"
        path = self.root / "outbox" / f"weekly-{tag}.txt"
        if (self.state.get("weekly_written") == tag or path.exists()
                or path.with_suffix(".sent").exists()):
            return
        since = self.state.get("weekly_written_at")
        if not isinstance(since, (int, float)) or since >= self.now:
            since = self.now - 7 * DAY
        if self.dry:  # _finish_errors does not log in a dry run
            recent = len(self.report.errors)
        else:
            recent = sum(1 for e in self.state.get("errors", []) if isinstance(e, dict)
                         and isinstance(e.get("at"), (int, float)) and since < e["at"] <= self.now)
        line = weekly_line(self.ledger, self.sessions, self.now, self.pricing, self.shadow_ids,
                           errors=recent, since=since, parked=self.report.parked)
        self.report.weekly = line
        if self.dry:
            self.plan(f"weekly line {tag}")
            return
        atomic_write(path, (line + "\n").encode("utf-8"))
        self.state["weekly_written"] = tag
        self.state["weekly_written_at"] = self.now
