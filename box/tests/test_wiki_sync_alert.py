"""droplet/hermes-wiki-sync.sh alerts the owner through the real remind-owner.sh.

A stub `docker` and a guard `hermes` (exit 97) come first on PATH, so no test can
reach a real one. The logging stub `hermes` is $HOME/.local/bin/hermes, which only
the wrapper's remind-owner call puts on PATH.

The writer tests give the wrapper a Unix stream socket as stdout and stderr, which
is what a systemd unit gets, and read the pid of the process behind each write the
way journald does (SO_PASSCRED).
"""
import json
import os
import shutil
import socket
import struct
import subprocess
from pathlib import Path

import pytest

DROPLET = Path(__file__).resolve().parents[2] / "droplet"
WIKI_PKG = DROPLET.parent / "wiki"
SCRIPT = DROPLET / "hermes-wiki-sync.sh"

DOCKER = """#!/usr/bin/env bash
python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' "$@" >> "$DOCKER_LOG"
rc=$(cat "$DOCKER_RC")
case "$rc" in
  0) echo pushed; printf '%s' "${STDOUT_TAIL:-}" ;;
  3) echo "Auto-merging alpha.md" >&2
     for i in $(seq 1 "${N_CONFLICTS:-1}"); do
       echo "CONFLICT (content): Merge conflict in page$i.md" >&2
     done
     echo "FATAL: rebase conflict, not pushed" >&2 ;;
  125) echo "docker: Error response from daemon: No such image" >&2 ;;
  *) echo "fatal: unable to access remote" >&2
     echo "FATAL: pull failed (see git's error above), not pushed" >&2 ;;
esac
exit "$rc"
"""

GUARD = "#!/usr/bin/env bash\necho 'guard hermes reached' >&2\nexit 97\n"

HERMES = """#!/usr/bin/env bash
python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' "$@" >> "$HERMES_LOG"
exit "$(cat "$HERMES_RC" 2>/dev/null || echo 0)"
"""


class Box:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.home = tmp_path / "home"
        self.scripts = self.home / ".hermes" / "scripts"
        self.scripts.mkdir(parents=True)
        self.repo = self.home / ".hermes/sandboxes/docker/default/home/hermes-wiki/.git"
        self.repo.mkdir(parents=True)
        self.state = self.home / ".hermes" / "state" / "wiki-sync-failing"
        bindir = tmp_path / "stubs"
        bindir.mkdir()
        for name, text in (("docker", DOCKER), ("hermes", GUARD)):
            (bindir / name).write_text(text)
            (bindir / name).chmod(0o755)
        local = self.home / ".local" / "bin"
        local.mkdir(parents=True)
        (local / "hermes").write_text(HERMES)
        (local / "hermes").chmod(0o755)
        self.docker_log = tmp_path / "docker.log"
        self.hermes_log = tmp_path / "hermes.log"
        self.hermes_rc = tmp_path / "hermes.rc"
        self.docker_rc = tmp_path / "docker.rc"
        self.env = {**os.environ, "HOME": str(self.home),
                    "PATH": f"{bindir}:{os.environ['PATH']}",
                    "DOCKER_LOG": str(self.docker_log), "DOCKER_RC": str(self.docker_rc),
                    "HERMES_LOG": str(self.hermes_log), "HERMES_RC": str(self.hermes_rc)}
        self.env.pop("REMIND_DELIVER", None)

    def run(self, rc, **extra):
        self.docker_rc.write_text(str(rc))
        r = subprocess.run(["bash", str(SCRIPT)], env={**self.env, **extra},
                           capture_output=True, text=True, timeout=30)
        assert "guard hermes reached" not in r.stderr
        return r

    def run_on_socket(self, rc):
        """Run with stdout and stderr on one Unix stream socket. Returns the wrapper's
        exit status and pid, and (writer pid, text) for each write that arrived."""
        self.docker_rc.write_text(str(rc))
        rd, wr = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        with rd, wr:
            rd.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
            rd.settimeout(30)
            p = subprocess.Popen(["bash", str(SCRIPT)], env=self.env,
                                 stdin=subprocess.DEVNULL, stdout=wr, stderr=wr)
            wr.close()
            writes = []
            while True:
                data, anc, _flags, _addr = rd.recvmsg(
                    65536, socket.CMSG_SPACE(struct.calcsize("3i")))
                if not data:
                    break
                (cred,) = [d for level, kind, d in anc
                           if level == socket.SOL_SOCKET and kind == socket.SCM_CREDENTIALS]
                writes.append((struct.unpack("3i", cred)[0], data.decode()))
            status = p.wait(timeout=30)
        return status, p.pid, writes

    def calls(self):
        if not self.hermes_log.exists():
            return []
        return [json.loads(x) for x in self.hermes_log.read_text().splitlines()]

    def messages(self):
        return [p.read_text() for p in sorted(self.scripts.glob("remind-*.txt"),
                                              key=lambda p: p.stat().st_mtime_ns)]


def test_needs_you_alerts_once_with_fatal_and_conflict_lines(tmp_path):
    b = Box(tmp_path)
    r = b.run(3)
    assert r.returncode == 3
    assert "CONFLICT (content): Merge conflict in page1.md" in r.stderr
    assert "FATAL: rebase conflict, not pushed" in r.stderr
    calls = b.calls()
    assert len(calls) == 1
    call = calls[0]
    assert call[:2] == ["cron", "create"]
    assert call[call.index("--name") + 1] == "reminder: wiki sync"
    assert call[-1] == "1m"
    (msg,) = b.messages()
    lines = msg.splitlines()
    assert lines[0] == "Wiki sync on the droplet is failing: FATAL: rebase conflict, not pushed"
    assert lines[1] == "CONFLICT (content): Merge conflict in page1.md"
    assert lines[2].startswith("failed runs: 1, first at ")
    assert lines[2].endswith(" UTC")
    assert lines[3] == 'See runbooks/wiki.md, "Sync fails".'
    assert b.state.exists()


def test_needs_you_four_times_alerts_once(tmp_path):
    b = Box(tmp_path)
    for _ in range(4):
        assert b.run(3).returncode == 3
    assert len(b.calls()) == 1


def test_conflict_lines_are_capped_at_ten(tmp_path):
    b = Box(tmp_path)
    b.run(3, N_CONFLICTS="13")
    (msg,) = b.messages()
    lines = msg.splitlines()
    assert sum(1 for x in lines if x.startswith("CONFLICT")) == 10
    assert "(+3 more)" in lines


@pytest.mark.parametrize("n, more", [(10, []), (11, ["(+1 more)"])])
def test_more_line_starts_at_the_eleventh_conflict(tmp_path, n, more):
    b = Box(tmp_path)
    b.run(3, N_CONFLICTS=str(n))
    (msg,) = b.messages()
    lines = msg.splitlines()
    assert [x for x in lines if x.startswith("CONFLICT")] == [
        f"CONFLICT (content): Merge conflict in page{i}.md" for i in range(1, 11)]
    assert [x for x in lines if x.startswith("(+")] == more


def test_conflict_output_larger_than_a_pipe_buffer_still_alerts(tmp_path):
    # 3000 CONFLICT lines are about 150 KB; a Linux pipe holds 64 KB. `head -n 10`
    # stops reading after 10 lines, so whatever feeds it through a pipe is killed
    # by SIGPIPE, and under `set -e -o pipefail` that would end the wrapper.
    b = Box(tmp_path)
    r = b.run(3, N_CONFLICTS="3000")
    assert r.returncode == 3
    assert len(b.calls()) == 1
    (msg,) = b.messages()
    lines = msg.splitlines()
    assert sum(1 for x in lines if x.startswith("CONFLICT")) == 10
    assert "(+2990 more)" in lines
    count, _first, alerted = b.state.read_text().split()
    assert (count, alerted) == ("1", "1")


def test_no_fatal_line_reports_the_exit_status(tmp_path):
    b = Box(tmp_path)
    for _ in range(3):
        assert b.run(125).returncode == 125
    assert b.calls() == []
    assert b.run(125).returncode == 125
    (msg,) = b.messages()
    assert msg.splitlines()[0] == "Wiki sync on the droplet is failing: exit status 125"


def test_transient_alerts_at_fourth_run_only(tmp_path):
    b = Box(tmp_path)
    for _ in range(3):
        assert b.run(1).returncode == 1
    assert b.calls() == []
    assert b.run(1).returncode == 1
    assert len(b.calls()) == 1
    (msg,) = b.messages()
    assert msg.startswith("Wiki sync on the droplet is failing: FATAL: pull failed")
    assert "failed runs: 4, first at " in msg
    assert "CONFLICT" not in msg
    b.run(1)
    assert len(b.calls()) == 1


def test_needs_you_after_transient_alerts_on_that_run(tmp_path):
    b = Box(tmp_path)
    b.run(1)
    b.run(1)
    assert b.calls() == []
    b.run(3)
    assert len(b.calls()) == 1
    assert "failed runs: 3, first at " in b.messages()[0]


def test_failed_alert_keeps_status_and_retries(tmp_path):
    b = Box(tmp_path)
    b.hermes_rc.write_text("1")
    r = b.run(3)
    assert r.returncode == 3
    assert len(b.calls()) == 1
    b.hermes_rc.write_text("0")
    assert b.run(3).returncode == 3
    assert len(b.calls()) == 2
    assert b.run(3).returncode == 3
    assert len(b.calls()) == 2


def test_recovery_message_after_alert(tmp_path):
    b = Box(tmp_path)
    b.run(3)
    r = b.run(0)
    assert r.returncode == 0
    assert r.stdout == "pushed\n"
    assert len(b.calls()) == 2
    assert b.messages()[-1] == "Wiki sync on the droplet recovered after 1 failed run(s).\n"
    assert not b.state.exists()


def test_short_transient_streaks_never_alert(tmp_path):
    b = Box(tmp_path)
    for rc in (1, 1, 1, 0, 1, 1, 1):
        assert b.run(rc).returncode == rc
    assert b.calls() == []


def test_missing_wiki_repo_counts_as_failed_run(tmp_path):
    b = Box(tmp_path)
    shutil.rmtree(b.repo.parent)
    for _ in range(4):
        r = b.run(0)
        assert r.returncode == 1
        assert "FATAL: wiki repo missing" in r.stderr
    assert not b.docker_log.exists()
    assert len(b.calls()) == 1
    assert "FATAL: wiki repo missing" in b.messages()[0]


@pytest.mark.parametrize("rc, repo, expected", [
    (0, True, ["pushed"]),
    (3, True, ["Auto-merging alpha.md",
               "CONFLICT (content): Merge conflict in page1.md",
               "FATAL: rebase conflict, not pushed"]),
    (1, True, ["fatal: unable to access remote",
               "FATAL: pull failed (see git's error above), not pushed"]),
    (1, False, None),
])
def test_the_wrapper_itself_writes_the_output(tmp_path, rc, repo, expected):
    # journald finds a line's unit from the cgroup of the process that wrote it. In a
    # user unit, a writer that has exited by then (cat, tee) gets no unit, and its
    # lines are missing from `journalctl --user -u hermes-wiki-sync`. The wrapper is
    # the unit's main process, so every line must come from its own pid.
    b = Box(tmp_path)
    if not repo:
        shutil.rmtree(b.repo.parent)
        expected = [f"FATAL: wiki repo missing at {b.repo.parent}"]
    status, pid, writes = b.run_on_socket(rc)
    assert status == rc
    assert "".join(text for _, text in writes).splitlines() == expected
    assert [(w, text) for w, text in writes if w != pid] == []


@pytest.mark.parametrize("tail", ["last line, no newline", "  two  spaces \\n a\\tb\\", "\n\n"])
def test_stdout_is_the_containers_byte_for_byte(tmp_path, tail):
    b = Box(tmp_path)
    r = b.run(0, STDOUT_TAIL=tail)
    assert r.returncode == 0
    assert r.stdout == "pushed\n" + tail
    assert r.stderr == ""


def test_docker_gets_todays_arguments(tmp_path):
    b = Box(tmp_path)
    b.run(0)
    sbx = b.home / ".hermes/sandboxes/docker/default/home"
    (args,) = [json.loads(x) for x in b.docker_log.read_text().splitlines()]
    (src,) = [a.rsplit(":/opt/wiki:ro", 1)[0] for a in args if a.endswith(":/opt/wiki:ro")]
    assert os.path.realpath(src) == str(WIKI_PKG.resolve())  # catches: a package the container cannot import
    assert args == ["run", "--rm",
                    "-v", f"{sbx}:/root",
                    "-v", f"{DROPLET / 'wiki-git-sync.sh'}:/opt/wiki-git-sync.sh:ro",
                    "-v", f"{src}:/opt/wiki:ro",
                    "-e", "HOME=/root",
                    "-e", "PYTHONPATH=/opt/wiki",
                    "hermes-sandbox:latest",
                    "bash", "/opt/wiki-git-sync.sh", "/root/hermes-wiki"]
    assert b.calls() == []
