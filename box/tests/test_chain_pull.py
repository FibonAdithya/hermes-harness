"""box/chain-pull.sh with a stub git first on PATH and a stub deploy verb (never the real ones)."""
import json
import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "chain-pull.sh"
A = "a" * 40
B = "b" * 40

GIT = """#!/usr/bin/env bash
echo "$*" >> "$STUB_DIR/git.log"
case "$*" in
  *" fetch "*) exit "${FETCH_RC:-0}" ;;
  *"rev-parse origin/main") echo "$WANT_SHA" ;;
esac
exit 0
"""

# Logs its stdin, prints VERB_OUT and exits VERB_RC, like a refusing or deploying verb.
VERB = """#!/usr/bin/env bash
cat > "$STUB_DIR/verb.stdin"
echo called >> "$STUB_DIR/verb.calls"
printf '%s\\n' "$VERB_OUT"
exit "${VERB_RC:-0}"
"""


def _setup(tmp_path):
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    (stubs / "git").write_text(GIT)
    (stubs / "git").chmod(0o755)
    verb = tmp_path / "deploy"
    verb.write_text(VERB)
    verb.chmod(0o755)
    home = tmp_path / "home"
    (home / "chain").mkdir(parents=True)
    (home / ".local" / "share").mkdir(parents=True)
    return stubs, verb, home


def _run(tmp_path, want, verb_rc=0, verb_out='{"deployed": "x", "target": "chain"}', fetch_rc=0):
    stubs, verb, home = tmp_path / "stubs", tmp_path / "deploy", tmp_path / "home"
    if not stubs.exists():
        stubs, verb, home = _setup(tmp_path)
    (tmp_path / "verb.calls").unlink(missing_ok=True)
    (tmp_path / "verb.stdin").unlink(missing_ok=True)
    env = {**os.environ, "HOME": str(home), "PATH": f"{stubs}:{os.environ['PATH']}",
           "STUB_DIR": str(tmp_path), "WANT_SHA": want, "CHAIN_PULL_VERB": str(verb),
           "VERB_RC": str(verb_rc), "VERB_OUT": verb_out, "FETCH_RC": str(fetch_rc)}
    r = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=30)
    return r, home


def _share(home):
    return home / ".local" / "share"


def _called(tmp_path):
    return (tmp_path / "verb.calls").exists()


def test_up_to_date_does_not_deploy(tmp_path):
    _setup(tmp_path)
    (_share(tmp_path / "home") / "chain-deployed.sha").write_text(A)
    r, _ = _run(tmp_path, A)
    assert r.returncode == 0, r.stderr
    assert not _called(tmp_path)


def test_new_main_deploys_that_sha(tmp_path):
    _setup(tmp_path)
    (_share(tmp_path / "home") / "chain-deployed.sha").write_text(A)
    r, home = _run(tmp_path, B)
    assert r.returncode == 0, r.stderr
    assert json.loads((tmp_path / "verb.stdin").read_text()) == {"target": "chain", "sha": B}


def test_no_stamp_deploys(tmp_path):
    r, _ = _run(tmp_path, B)
    assert r.returncode == 0, r.stderr
    assert json.loads((tmp_path / "verb.stdin").read_text()) == {"target": "chain", "sha": B}


def test_success_clears_failed_stamp(tmp_path):
    _setup(tmp_path)
    (_share(tmp_path / "home") / "chain-pull-failed.sha").write_text(A)
    r, home = _run(tmp_path, B)
    assert r.returncode == 0, r.stderr
    assert not (_share(home) / "chain-pull-failed.sha").exists()


def test_refusal_records_failed_sha_and_fails(tmp_path):
    out = '{"error": "make check failed at bbbbbbbbbbbb; back on aaaaaaaaaaaa: boom"}'
    r, home = _run(tmp_path, B, verb_rc=2, verb_out=out)
    assert r.returncode == 1
    assert (_share(home) / "chain-pull-failed.sha").read_text().strip() == B
    assert "make check failed" in r.stdout + r.stderr


def test_failed_sha_is_not_retried(tmp_path):
    _run(tmp_path, B, verb_rc=2, verb_out='{"error": "make check failed"}')
    r, _ = _run(tmp_path, B)
    assert r.returncode == 0, r.stderr
    assert not _called(tmp_path)


def test_main_moving_past_failed_sha_deploys_again(tmp_path):
    _run(tmp_path, A, verb_rc=2, verb_out='{"error": "make check failed"}')
    r, home = _run(tmp_path, B)
    assert r.returncode == 0, r.stderr
    assert json.loads((tmp_path / "verb.stdin").read_text()) == {"target": "chain", "sha": B}
    assert not (_share(home) / "chain-pull-failed.sha").exists()


def test_busy_lock_is_retried_next_tick(tmp_path):
    r, home = _run(tmp_path, B, verb_rc=2, verb_out='{"error": "a deploy is already running"}')
    assert r.returncode == 0, r.stderr
    assert not (_share(home) / "chain-pull-failed.sha").exists()
    r, _ = _run(tmp_path, B)
    assert _called(tmp_path)


def test_fetch_failure_fails_without_deploying(tmp_path):
    r, home = _run(tmp_path, B, fetch_rc=1)
    assert r.returncode != 0
    assert not _called(tmp_path)
    assert not (_share(home) / "chain-pull-failed.sha").exists()


def test_main_moving_during_deploy_is_retried_next_tick(tmp_path):
    # main moved between this script's fetch and the verb's: not a failure of the commit
    out = '{"error": "main is at cccccccccccc, not the approved bbbbbbbbbbbb; request a new deploy"}'
    r, home = _run(tmp_path, B, verb_rc=2, verb_out=out)
    assert r.returncode == 0, r.stderr
    assert not (_share(home) / "chain-pull-failed.sha").exists()
