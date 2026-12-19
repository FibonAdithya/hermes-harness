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
        [d, "container", "prune", "-f", "--filter", "until=336h"],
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
    for fn in docker_fns():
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
