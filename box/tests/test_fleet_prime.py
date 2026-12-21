"""box/fleet-prime.sh: fill the offline package caches from origin/<base>, then start fleet.

Agents install offline (their role prompts forbid network use), so a lockfile change on
the integration branch breaks every task until ~/.cache/uv and ~/.npm hold the new
packages. These tests run the real script against real git repos, with uv and npm faked.
"""
import os
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PRIME = REPO / "box" / "fleet-prime.sh"


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def _fake(path: Path, log: Path, rc: int = 0) -> None:
    """A tool that records its cwd, the commit checked out there and its arguments."""
    path.write_text(f'#!/bin/sh\n{{ echo "cwd=$(pwd)"; echo "head=$(git rev-parse HEAD)"; '
                    f'for a in "$@"; do echo "[$a]"; done; echo end; }} >> "{log}"\nexit {rc}\n')
    path.chmod(0o755)


def setup(tmp_path: Path, uv_rc: int = 0, npm_rc: int = 0):
    """A remote with `integration` one commit ahead of `main`, carrying the lockfiles, and
    the box checkout cloned from it on `main` with no local `integration`."""
    remote = tmp_path / "remote"
    remote.mkdir()
    git(remote, "init", "-q", "-b", "main")
    git(remote, "config", "user.email", "t@example.invalid")
    git(remote, "config", "user.name", "t")
    (remote / "README").write_text("r\n")
    git(remote, "add", "README")
    git(remote, "commit", "-q", "-m", "main")
    git(remote, "checkout", "-q", "-b", "integration")
    (remote / "uv.lock").write_text("lock\n")
    for d in ("web", "tools/vendor/pkg"):
        (remote / d).mkdir(parents=True)
        (remote / d / "package-lock.json").write_text("{}\n")
    git(remote, "add", "uv.lock", "web/package-lock.json", "tools/vendor/pkg/package-lock.json")
    git(remote, "commit", "-q", "-m", "lockfiles")
    want = git(remote, "rev-parse", "HEAD")
    git(remote, "checkout", "-q", "main")
    work = tmp_path / "TIG" / "target"
    subprocess.run(["git", "clone", "-q", str(remote), str(work)], check=True)

    home, fake = tmp_path / "home", tmp_path / "bin"
    (home / ".local" / "bin").mkdir(parents=True)
    fake.mkdir()
    uv_log, npm_log = tmp_path / "uv.log", tmp_path / "npm.log"
    _fake(home / ".local" / "bin" / "uv", uv_log, uv_rc)
    _fake(fake / "npm", npm_log, npm_rc)
    # A uv on PATH that records nothing: only the absolute ~/.local/bin/uv may be used.
    (fake / "uv").write_text("#!/bin/sh\nexit 0\n")
    (fake / "uv").chmod(0o755)
    env = {"HOME": str(home), "PATH": f"{fake}:/usr/bin:/bin"}
    return work, env, want, uv_log, npm_log


def prime(work: Path, env: dict, base: str, tmp_path: Path):
    out = tmp_path / "ran.txt"
    cmd = ["sh", "-c", f'pwd > "{out}"; for a in "$@"; do echo "[$a]" >> "{out}"; done; exit 7', "fleet",
           "run", "two words"]
    p = subprocess.run([str(PRIME), base, *cmd], cwd=work, env=env, capture_output=True, text=True,
                       timeout=60, check=False)
    return p, out


def _calls(log: Path) -> list[list[str]]:
    calls, cur = [], []
    for line in log.read_text().splitlines():
        if line == "end":
            calls.append(cur)
            cur = []
        else:
            cur.append(line)
    return calls


def test_fills_both_caches_from_origin_base_in_a_throwaway_worktree(tmp_path):
    work, env, want, uv_log, npm_log = setup(tmp_path)
    p, out = prime(work, env, "integration", tmp_path)

    [uv] = _calls(uv_log)
    assert uv[1] == f"head={want}"
    assert uv[2:] == ["[sync]", "[--locked]", "[--quiet]"]
    tree = uv[0].removeprefix("cwd=")
    assert Path(tree) != work and not Path(tree).exists()
    # One npm ci, for web/. Lockfiles more than two levels down belong to vendored code.
    [npm] = _calls(npm_log)
    assert npm[:2] == [f"cwd={tree}", f"head={want}"]
    assert npm[2:] == ["[--prefix]", "[./web]", "[ci]", "[--ignore-scripts]", "[--no-audit]", "[--no-fund]"]
    # The box checkout is untouched and keeps no extra worktree.
    assert git(work, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert len(git(work, "worktree", "list").splitlines()) == 1
    # Then the fleet command runs in the checkout with its arguments unchanged, and its
    # exit code is the script's.
    assert p.returncode == 7, p.stderr
    assert out.read_text().splitlines() == [str(work), "[run]", "[two words]"]


def test_a_failed_fill_is_reported_and_fleet_still_starts(tmp_path):
    work, env, _, _, _ = setup(tmp_path, uv_rc=1, npm_rc=1)
    p, out = prime(work, env, "integration", tmp_path)
    assert "fleet-prime: uv sync --locked failed at origin/integration" in p.stderr
    assert "fleet-prime: npm ci in ./web failed at origin/integration" in p.stderr
    assert p.returncode == 7
    assert out.read_text().splitlines()[0] == str(work)
    assert len(git(work, "worktree", "list").splitlines()) == 1


def test_a_base_missing_on_origin_is_reported_and_fleet_still_starts(tmp_path):
    work, env, _, uv_log, npm_log = setup(tmp_path)
    p, out = prime(work, env, "no-such-branch", tmp_path)
    assert "fleet-prime: git fetch origin no-such-branch failed; caches not filled" in p.stderr
    assert not uv_log.exists() and not npm_log.exists()
    assert p.returncode == 7
    assert out.read_text().splitlines()[0] == str(work)


def test_no_lockfiles_means_no_installs(tmp_path):
    work, env, _, uv_log, npm_log = setup(tmp_path)
    p, _ = prime(work, env, "main", tmp_path)
    assert p.returncode == 7, p.stderr
    assert not uv_log.exists() and not npm_log.exists()
    assert "fleet-prime" not in p.stderr
