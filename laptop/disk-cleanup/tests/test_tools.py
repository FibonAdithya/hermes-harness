import subprocess

import pytest

import disk_cleanup
from conftest import FakeRun
from disk_cleanup import TIER1, Skip, docker_step, uv_prune

DOCKER_NAMES = ["docker-build-cache", "docker-dangling-images", "docker-stopped-containers"]


def docker_fns():
    table = dict(TIER1)
    return [table[n] for n in DOCKER_NAMES]


def prune_calls(run):
    return [argv for argv, _ in run.calls if "prune" in argv]


def test_docker_prune_commands(cfg):
    run = FakeRun()
    for fn in docker_fns():
        fn(cfg, run, 0.0)
    d = cfg.docker
    assert prune_calls(run) == [
        [d, "builder", "prune", "-f", "--filter", "until=72h"],
        [d, "image", "prune", "-f"],
    ]
    assert [a for a, _ in run.calls if a[1] == "info"] == [[d, "info"]] * 3


def test_docker_down_skips_all_three(cfg):
    run = FakeRun({f"{cfg.docker} info": subprocess.CompletedProcess([], 1, "", "daemon down")})
    for fn in docker_fns():
        with pytest.raises(Skip):
            fn(cfg, run, 0.0)
    assert prune_calls(run) == []


def test_docker_missing_binary_skips(cfg):
    def run(argv, **kw):
        raise FileNotFoundError(argv[0])

    for fn in docker_fns():
        with pytest.raises(Skip):
            fn(cfg, run, 0.0)


def test_docker_timeout_skips(cfg):
    def run(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 20)

    with pytest.raises(Skip):
        docker_step(cfg, run, ["image", "prune", "-f"])


def test_docker_dry_run_runs_no_prune(cfg):
    cfg.dry_run = True
    run = FakeRun()
    for fn in docker_fns()[:2]:
        assert fn(cfg, run, 0.0).startswith("would run: docker ")
    assert prune_calls(run) == []


def test_uv_lock_is_skip(cfg):
    msg = "error: Timeout (10s) when waiting for lock on /x"
    run = FakeRun({f"{cfg.uv} cache prune": subprocess.CompletedProcess([], 2, "", msg)})
    with pytest.raises(Skip):
        uv_prune(cfg, run)
    assert run.calls[0][1]["env"]["UV_LOCK_TIMEOUT"] == "10"


def test_uv_never_forces(cfg):
    run = FakeRun()
    uv_prune(cfg, run)
    assert [a for a, _ in run.calls] == [[cfg.uv, "cache", "prune"]]
    assert all("--force" not in a for a, _ in run.calls)


def test_uv_other_error_fails(cfg):
    run = FakeRun({f"{cfg.uv} cache prune": subprocess.CompletedProcess([], 2, "", "error: permission denied")})
    with pytest.raises(RuntimeError):
        uv_prune(cfg, run)


def test_uv_dry_run(cfg):
    cfg.dry_run = True
    run = FakeRun()
    assert uv_prune(cfg, run) == "would run: uv cache prune"
    assert run.calls == []


def test_tier1_order():
    assert [n for n, _ in TIER1] == [
        "claude-scratch", "pytest-tmp", *DOCKER_NAMES, "uv-cache",
    ]


NOW_DT = "2026-12-19T12:00:00+00:00"


def _now():
    import datetime

    return datetime.datetime.fromisoformat(NOW_DT).timestamp()


def _containers(cfg, finished: dict, dry=False):
    ids = list(finished)
    inspect = "\n".join(f"{i} {v}" for i, v in finished.items()) + "\n"
    cfg.dry_run = dry
    run = FakeRun(
        {
            f"{cfg.docker} ps": subprocess.CompletedProcess([], 0, "\n".join(ids) + "\n", ""),
            f"{cfg.docker} inspect": subprocess.CompletedProcess([], 0, inspect, ""),
        }
    )
    note = dict(TIER1)["docker-stopped-containers"](cfg, run, _now())
    return run, note


def rm_calls(run):
    return [a for a, _ in run.calls if "rm" in a]


def test_containers_only_old_ones_removed(cfg):
    run, note = _containers(
        cfg,
        {"aaa": "2026-12-04T11:00:00.123456789Z", "bbb": "2026-12-06T12:00:00.987654321Z"},
    )
    assert rm_calls(run) == [[cfg.docker, "rm", "aaa"]]
    assert [a for a, _ in run.calls if a[1] == "ps"] == [
        [cfg.docker, "ps", "-a", "--filter", "status=exited", "--format", "{{.ID}}"]
    ]
    assert note == "removed 1"


def test_containers_offset_parses(cfg):
    run, _ = _containers(cfg, {"aaa": "2026-11-01T00:00:00+01:00"})
    assert rm_calls(run) == [[cfg.docker, "rm", "aaa"]]


def test_containers_zero_time_and_garbage_kept(cfg):
    run, note = _containers(cfg, {"aaa": "0001-01-01T00:00:00Z", "bbb": "garbage"})
    assert rm_calls(run) == []
    assert note == "removed 0"


def test_containers_none_exited(cfg):
    run = FakeRun()
    note = dict(TIER1)["docker-stopped-containers"](cfg, run, _now())
    assert note == "removed 0"
    assert not [a for a, _ in run.calls if a[1] in ("inspect", "rm")]


def test_containers_dry_run_never_removes(cfg):
    run, note = _containers(cfg, {"aaa": "2026-11-01T00:00:00Z"}, dry=True)
    assert rm_calls(run) == []
    assert "aaa" in note


def test_uv_blocking_error_is_not_lock_skip(cfg):
    run = FakeRun({f"{cfg.uv} cache prune": subprocess.CompletedProcess([], 2, "", "error: blocking call failed")})
    with pytest.raises(RuntimeError):
        uv_prune(cfg, run)


def test_empty_stderr_falls_back_to_exit_code(cfg):
    run = FakeRun({f"{cfg.uv} cache prune": subprocess.CompletedProcess([], 3, "", "")})
    with pytest.raises(RuntimeError, match="exit 3"):
        uv_prune(cfg, run)
