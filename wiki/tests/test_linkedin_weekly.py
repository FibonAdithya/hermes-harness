"""Tests for the weekly LinkedIn job on the droplet: its script, prompt, skill and installer."""
import importlib.util
import re
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

from hermes_wiki.linkedin_notes import HOOKS, TOPICS, parse_notes
from hermes_wiki.linkedin_page import render_page
from test_linkedin_stats import DAY, after, fig, snap
from test_worklist_shim import INJECTION_PHRASES

DROPLET = Path(__file__).resolve().parents[2] / "droplet"
PROMPT = DROPLET / "prompts" / "linkedin-weekly.md"
SKILL = DROPLET / "skills" / "linkedin-post-notes" / "SKILL.md"
END = after(8)
WIKI = Path("/sbx/hermes-wiki")


@pytest.fixture
def weekly():
    spec = importlib.util.spec_from_file_location("linkedin_weekly", DROPLET / "linkedin-weekly.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeRun:
    def __init__(self, stdout="", returncode=0, exc=None):
        self.stdout, self.returncode, self.exc, self.calls = stdout, returncode, exc, []

    def __call__(self, argv, **kw):
        self.calls.append((list(argv), kw))
        if self.exc:
            raise self.exc
        return subprocess.CompletedProcess(argv, self.returncode, stdout=self.stdout, stderr="docker: no\n")


def page():
    return render_page([snap(END, [fig(DAY)])], "", END)


def test_ready_at_seven_days_and_needed_at_eight(weekly, capsys):
    # the page is a real render_page result, so the script and the renderer cannot drift apart
    for days, status in ((7, "READY"), (8, "EXPORT_NEEDED")):
        today = END + timedelta(days=days)
        assert weekly.main(WIKI, run=FakeRun(page()), today=today) == 0
        out = capsys.readouterr().out
        assert out.startswith(f"STATUS: {status}\nTODAY: {today}\n")
        assert out.endswith(f"\n\n{page()}")
        assert ("## Posts to report" in out) == (status == "READY")


def _to_report(out):
    return out.split("## Posts to report\n", 1)[1].split("\n---\n", 1)[0].strip()


def test_posts_to_report_are_those_of_the_last_21_days(weekly, capsys):
    today = after(30)
    figs = [fig(after(d), slug=f"day-{d}") for d in (0, 8, 9, 20)]
    text = render_page([snap(after(16), figs[:3]), snap(after(29), figs)], "", today)
    assert weekly.main(WIKI, run=FakeRun(text), today=today) == 0
    rows = _to_report(capsys.readouterr().out).splitlines()
    assert ["day 20" in rows[0], "day 9" in rows[1]] == [True, True] and len(rows) == 2
    assert all(r in text.splitlines() for r in rows)  # copied unchanged


def test_no_posts_to_report_is_said(weekly, capsys):
    text = render_page([snap(after(30), [fig(DAY)])], "", after(30))
    weekly.main(WIKI, run=FakeRun(text), today=after(30))
    assert _to_report(capsys.readouterr().out) == "None."


def test_missing_page_needs_an_export(weekly, capsys):
    assert weekly.main(WIKI, run=FakeRun(returncode=44), today=date(2027, 1, 4)) == 0
    assert capsys.readouterr().out == "STATUS: EXPORT_NEEDED\nTODAY: 2027-01-04\n"


@pytest.mark.parametrize("run", [
    FakeRun(page(), returncode=125),
    FakeRun(exc=subprocess.TimeoutExpired("docker", 60)),
    FakeRun(exc=FileNotFoundError("docker")),
    FakeRun(""),
    FakeRun("Latest export: soon.\n"),
    FakeRun("Latest export: 2026-12-19 to 2026-13-45. Posts known: 1\n"),
])
def test_failures_are_fatal(weekly, capsys, run):
    assert weekly.main(WIKI, run=run, today=END) == 1
    got = capsys.readouterr()
    assert got.out == "" and got.err.startswith("FATAL: ")


def test_wiki_is_mounted_read_only(weekly):
    run = FakeRun(page())
    weekly.main(WIKI, run=run, today=END)
    ((argv, kw),) = run.calls
    assert "/sbx/hermes-wiki:/wiki:ro" in argv and "--network=none" in argv
    assert kw["timeout"]


def test_container_command_reads_the_page_or_exits_44(weekly, tmp_path):
    # run the container's shell command on a local folder in place of /wiki
    def local(argv, **kw):
        assert argv[-3:-1] == ["sh", "-c"]
        return subprocess.run(["sh", "-c", argv[-1].replace("/wiki/", f"{tmp_path}/")], **kw)

    with pytest.raises(weekly.NoPage):
        weekly.read_page(WIKI, run=local)
    (tmp_path / "linkedin").mkdir()
    (tmp_path / "linkedin" / "performance.md").write_text("hello\n")
    assert weekly.read_page(WIKI, run=local) == "hello\n"


def test_prompt_and_skill_avoid_scanner_phrases():
    for path in (PROMPT, SKILL):
        low = path.read_text(encoding="utf-8").lower()
        assert [p for p in INJECTION_PHRASES if p in low] == []


def test_prompt_handles_both_statuses():
    text = PROMPT.read_text(encoding="utf-8")
    assert "`STATUS: READY`" in text and "`STATUS: EXPORT_NEEDED`" in text
    assert '"Posts to report"' in text


def test_skill_lists_every_topic_and_hook():
    lines = SKILL.read_text(encoding="utf-8").splitlines()
    for start, values in (("- Topics:", TOPICS), ("- Hooks:", HOOKS)):
        (line,) = [ln for ln in lines if ln.startswith(start)]
        assert tuple(re.findall(r"`([^`]+)`", line)) == values


def test_skill_example_parses():
    text = SKILL.read_text(encoding="utf-8")
    (example,) = re.findall(r"````markdown\n(.*?)````", text, re.S)
    notes, problems = parse_notes(example)
    assert problems == {}
    (note,) = notes.values()
    assert note.draft and note.text and note.url.endswith("AbCd")


def test_installer_copies_script_and_skill(tmp_path):
    repo = tmp_path / "hermes-harness"
    repo.mkdir()
    (repo / "droplet").symlink_to(DROPLET)
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}
    for _ in range(2):  # safe to run again
        r = subprocess.run(["bash", str(DROPLET / "install-linkedin.sh")], env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    script = tmp_path / ".hermes/scripts/linkedin-weekly.py"
    assert not script.is_symlink() and script.read_bytes() == (DROPLET / "linkedin-weekly.py").read_bytes()
    skill = tmp_path / ".hermes/skills/content/linkedin-post-notes/SKILL.md"
    assert skill.read_bytes() == SKILL.read_bytes()
