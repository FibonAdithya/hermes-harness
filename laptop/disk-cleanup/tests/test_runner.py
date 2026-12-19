import disk_cleanup
from disk_cleanup import Skip, StepResult, log_line, main, run_step
from conftest import FakeRun


def seq(*values):
    it = iter(values)
    return lambda: next(it)


def test_run_step_measures_freed():
    r = run_step("x", lambda: "note", seq(100, 350))
    assert r == StepResult("x", "ok", 250, "note")


def test_run_step_never_negative():
    r = run_step("x", lambda: "n", seq(350, 100))
    assert r.freed == 0


def test_run_step_skip():
    def fn():
        raise Skip("docker down")

    r = run_step("x", fn, seq(1, 1))
    assert r.status == "skipped"
    assert r.note == "docker down"


def test_run_step_failure_does_not_raise():
    def fn():
        raise RuntimeError("boom")

    r = run_step("x", fn, seq(1, 1))
    assert r.status == "failed"
    assert "boom" in r.note


def test_main_exit_code(cfg, monkeypatch, capsys):
    def bad(cfg, run, free):
        raise RuntimeError("boom")

    def good(cfg, run, free):
        return "fine"

    big = lambda: cfg.threshold * 2
    monkeypatch.setattr(disk_cleanup, "TIER1", [("bad", bad), ("good", good)])
    assert main([], cfg=cfg, run=FakeRun({}), free_bytes=big) == 1
    out = capsys.readouterr().out
    assert "step=bad status=failed" in out
    assert "step=good status=ok" in out
    monkeypatch.setattr(disk_cleanup, "TIER1", [("good", good)])
    assert main([], cfg=cfg, run=FakeRun({}), free_bytes=big) == 0


def test_main_runs_tier2_only_below_threshold(cfg, monkeypatch):
    calls = []
    monkeypatch.setattr(disk_cleanup, "TIER1", [])
    monkeypatch.setattr(
        disk_cleanup, "report_and_todo", lambda c, r, f: calls.append(f) or "ok"
    )
    main([], cfg=cfg, run=FakeRun({}), free_bytes=lambda: cfg.threshold - 1)
    assert calls == [cfg.threshold - 1]
    calls.clear()
    main([], cfg=cfg, run=FakeRun({}), free_bytes=lambda: cfg.threshold)
    assert calls == []


def test_log_line():
    assert (
        log_line(StepResult("uv", "ok", 3 * 1024**3, "pruned"))
        == "step=uv status=ok freed=3.0G note=pruned"
    )


def test_dry_run_reaches_main_and_deletes_nothing(cfg):
    import os

    old = cfg.tmp / "claude-1000" / "s" / "old"
    (old / "sub").mkdir(parents=True)
    (old / "sub" / "f").write_text("x")
    t = 1_000_000_000.0
    for p in (old / "sub" / "f", old / "sub", old):
        os.utime(p, (t, t))
    run = FakeRun({})
    main(["--dry-run"], cfg=cfg, run=run, free_bytes=lambda: 10**15)
    assert old.exists()
    for argv, _ in run.calls:
        assert "prune" not in argv and "rm" not in argv


def test_from_env_dry_run():
    assert disk_cleanup.Config.from_env(True).dry_run is True


def test_threshold_gib_flag(cfg, monkeypatch):
    called = []
    monkeypatch.setattr(disk_cleanup, "TIER1", [])
    monkeypatch.setattr(disk_cleanup, "report_and_todo", lambda c, r, f: called.append(c.threshold) or "ok")
    main(["--threshold-gib", "5000"], cfg=cfg, run=FakeRun({}), free_bytes=lambda: 100 * 1024**3)
    assert called == [5000 * 1024**3]


def test_main_passes_dry_run_to_from_env(monkeypatch):
    seen = []

    def fake(dry_run):
        seen.append(dry_run)
        raise SystemExit(0)

    monkeypatch.setattr(disk_cleanup.Config, "from_env", staticmethod(fake))
    try:
        main(["--dry-run"], run=FakeRun({}), free_bytes=lambda: 10**15)
    except SystemExit:
        pass
    assert seen == [True]
