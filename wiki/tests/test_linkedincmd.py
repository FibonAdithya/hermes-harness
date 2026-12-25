import hashlib
import io
import json
import os
import sys
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from hermes_wiki import cli
from hermes_wiki.config import WikiConfig
from hermes_wiki.linkedincmd import run_ingest
from hermes_wiki.todos import Conflict, StoreError, TodoError, WriteUncertain
from hermes_wiki.todotree import DryTree
from linkedinfixture import make_export, pid, post_row, url

WIKI = Path(__file__).parents[1]
NOW = datetime(2026, 12, 28, 9, tzinfo=timezone.utc)
START, END, DAY = date(2026, 12, 19), date(2026, 12, 25), date(2026, 12, 20)
SNAPS, PAGE, NOTES = "linkedin/snapshots-2026.jsonl", "linkedin/performance.md", "linkedin/post-notes.md"
NAME = "AggregateAnalytics_Someone_2026-12-19_2026-12-25.xlsx"


class Env:
    def __init__(self, tmp):
        self.cfg = WikiConfig(root=tmp / "root", source="claude-laptop", state_dir=tmp / "state")
        self.downloads = tmp / "Downloads"
        self.downloads.mkdir()
        self.tree = DryTree(tmp / "dry")
        self.todos = []
        self.sleeps = []

    @property
    def dry(self):
        return self.tree.dir

    @property
    def state_file(self):
        return self.cfg.state_dir / "linkedin-state.json"

    def state(self):
        return json.loads(self.state_file.read_text())

    def add(self, name=NAME, age=120, now=NOW, **kw):
        path = make_export(self.downloads / name, **{"start": START, "end": END,
                                                     "posts": [post_row(url(pid(DAY)), DAY)], **kw})
        self.touch(path, age, now)
        return path

    def touch(self, path, age=120, now=NOW):
        os.utime(path, (now.timestamp() - age,) * 2)

    def lines(self, rel=SNAPS):
        path = self.dry / rel
        return [json.loads(ln) for ln in path.read_text().splitlines()] if path.exists() else []

    def run(self, *, tree=None, now=NOW, cfg=None, add_todo=None, dry_run=False, retry_rejected=False):
        self.out, self.err = io.StringIO(), io.StringIO()
        return run_ingest(cfg or self.cfg, tree=tree or self.tree, downloads=self.downloads, now=now,
                          dry_run=dry_run, retry_rejected=retry_rejected,
                          add_todo=add_todo or (lambda t, d: self.todos.append((t, d)) or "abc123"),
                          out=self.out, err=self.err, sleep=self.sleeps.append)


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class NoTree:
    def head(self, paths):
        raise AssertionError("the wiki was read")


class Tree:
    """The dry tree with a hook that runs before each commit."""

    def __init__(self, inner, before):
        self.inner, self.before, self.commits = inner, before, []

    def head(self, paths):
        return self.inner.head(paths)

    def commit(self, base, files, message):
        self.commits.append((files, message))
        self.before(len(self.commits), base, files, message)
        self.inner.commit(base, files, message)


def test_first_ingest_writes_snapshot_and_page(env):
    path = env.add()
    tree = Tree(env.tree, lambda *a: None)
    assert env.run(tree=tree) == 0
    (snap,) = env.lines()
    assert snap["sha256"] == sha(path) and snap["posts"][0]["id"] == pid(DAY)
    assert "Latest export: 2026-12-19 to 2026-12-25. Posts known: 1 " in (env.dry / PAGE).read_text()
    assert [(sorted(f), m) for f, m in tree.commits] == [([PAGE, SNAPS], "linkedin: ingest 1 export(s)")]
    assert env.state() == {"ingested": [sha(path)], "rejected": {}}


def test_second_run_makes_no_tree_call(env):
    env.add()
    assert env.run() == 0
    assert env.run(tree=NoTree()) == 0


def test_same_file_twice_is_one_snapshot(env):
    path = env.add()
    copy = path.with_name(path.stem + "(1).xlsx")
    copy.write_bytes(path.read_bytes())
    env.touch(copy)
    assert env.run() == 0
    assert len(env.lines()) == 1


def test_hash_already_in_wiki_is_not_added_again(env):
    path = env.add()
    env.run()
    env.state_file.unlink()
    tree = Tree(env.tree, lambda *a: None)
    assert env.run(tree=tree) == 0
    assert len(env.lines()) == 1 and tree.commits == []
    assert env.state()["ingested"] == [sha(path)]


def test_fresh_file_waits(env):
    path = env.add(age=59)
    assert env.run(tree=NoTree()) == 0
    env.touch(path, 60)
    assert env.run() == 0
    assert len(env.lines()) == 1


def test_new_year(env):
    env.add(start=date(2026, 12, 25), end=date(2026, 12, 31))
    env.run()
    later = datetime(2027, 1, 9, tzinfo=timezone.utc)
    second = date(2027, 1, 2)
    env.add("AggregateAnalytics_b.xlsx", now=later, start=date(2027, 1, 1), end=date(2027, 1, 7),
            posts=[post_row(url(pid(second)), second)])
    assert env.run(now=later) == 0
    assert [s["end"] for s in env.lines()] == ["2026-12-31"]
    assert [s["end"] for s in env.lines("linkedin/snapshots-2027.jsonl")] == ["2027-01-07"]
    assert "Posts known: 2 " in (env.dry / PAGE).read_text()


def test_conflict_is_retried_on_fresh_content(env):
    env.add()
    other = json.dumps({"sha256": "other", "start": "2026-12-01", "end": "2026-12-07",
                        "account": {"impressions": 1, "members_reached": 1, "followers": 1},
                        "daily": [], "new_followers": [], "posts": [], "top": [], "followers_demo": [],
                        "viewers_demo": []})

    def land_first(n, base, files, message):
        if n == 1:
            (env.dry / "linkedin").mkdir(parents=True)
            (env.dry / SNAPS).write_text(other)  # no newline at the end: the next line must not join it
            raise Conflict()

    assert env.run(tree=Tree(env.tree, land_first)) == 0
    assert [s["sha256"] == "other" for s in env.lines()] == [True, False]
    assert len(env.sleeps) == 1


def raiser(exc):
    def before(*a):
        raise exc
    return before


def test_conflict_gives_up_after_five(env):
    env.add()
    tree = Tree(env.tree, raiser(Conflict()))
    assert env.run(tree=tree) == 1
    assert len(tree.commits) == 5 and len(env.sleeps) == 4
    assert not env.state_file.exists() or env.state()["ingested"] == []


def test_store_error_is_reported(env):
    env.add()
    assert env.run(tree=Tree(env.tree, raiser(StoreError("no network")))) == 1
    assert "no network" in env.err.getvalue()
    assert env.run() == 0 and len(env.lines()) == 1


def test_uncertain_write_is_retried_next_run(env):
    env.add()

    def landed(n, base, files, message):
        env.tree.commit(base, files, message)
        raise WriteUncertain()

    assert env.run(tree=Tree(env.tree, landed)) == 1
    assert len(env.lines()) == 1
    assert env.run() == 0
    assert len(env.lines()) == 1


BAD = {"sheets": {"FOLLOWERS": None}}


def test_rejected_file_makes_one_todo_over_two_runs_and_good_file_still_lands(env):
    bad = env.add("AggregateAnalytics_a.xlsx", **BAD)
    env.add()
    assert env.run() == 0
    assert env.run() == 0
    ((title, details),) = env.todos
    assert title == "LinkedIn export was not loaded: its format is not what we expect"
    text = "\n".join(details)
    assert bad.name in text and "missing sheet FOLLOWERS" in text
    assert "hermes-wiki linkedin ingest --retry-rejected" in text
    assert len(env.lines()) == 1
    assert env.state()["rejected"] == {sha(bad): "missing sheet FOLLOWERS"}


def test_todo_details_fit_the_limits(env):
    env.add("AggregateAnalytics_" + "n" * 220 + ".xlsx",
            posts=[post_row(url(pid(DAY)), DAY, Saves="\t9" * 300)])
    env.run()
    assert max(len(d) for d in env.todos[0][1]) <= 300
    assert not any(c in d for d in env.todos[0][1] for c in "\t\n")


def test_failed_todo_is_retried(env):
    def fail(title, details):
        raise TodoError("GitHub: no network")

    bad = env.add(**BAD)
    assert env.run(add_todo=fail) == 1
    assert env.run() == 0
    assert len(env.todos) == 1 and sha(bad) in env.state()["rejected"]


def test_retry_rejected(env):
    env.add(**BAD)
    env.run()
    assert env.run(retry_rejected=True) == 0
    assert len(env.todos) == 2


def test_damaged_snapshot_file_is_not_rewritten(env):
    env.add()
    (env.dry / "linkedin").mkdir(parents=True)
    (env.dry / SNAPS).write_text('{"sha256": "x"}\n<<<<<<< HEAD\n')
    assert env.run() == 1
    assert (env.dry / SNAPS).read_text() == '{"sha256": "x"}\n<<<<<<< HEAD\n'
    assert f"{SNAPS} line 2" in env.err.getvalue()


def test_dry_run_writes_nothing(env):
    env.add("AggregateAnalytics_a.xlsx", **BAD)
    env.add()
    assert env.run(dry_run=True, retry_rejected=True) == 0
    assert "# LinkedIn performance" in env.out.getvalue()
    assert "missing sheet FOLLOWERS" in env.err.getvalue()
    assert not env.dry.exists() and not env.state_file.exists() and env.todos == []


def test_dry_run_keeps_the_rejected_list(env):
    env.add(**BAD)
    env.run()
    before = env.state_file.read_bytes()
    assert env.run(dry_run=True, retry_rejected=True) == 0
    assert env.state_file.read_bytes() == before


def test_dry_run_says_when_nothing_is_new(env):
    assert env.run(dry_run=True) == 0
    assert "no new exports" in env.err.getvalue()


def test_downloads_unchanged(env):
    env.add("AggregateAnalytics_a.xlsx", **BAD)
    env.add()
    (env.downloads / "other.txt").write_text("x")

    def look():
        return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in env.downloads.iterdir()}

    before = look()
    env.run()
    assert look() == before


def test_post_notes_are_never_written(env):
    env.add()
    (env.dry / "linkedin").mkdir(parents=True)
    text = f"## {pid(DAY)}\n- topic: maths\n- hook: claim\n"
    (env.dry / NOTES).write_text(text)
    tree = Tree(env.tree, lambda *a: None)
    env.run(tree=tree)
    assert (env.dry / NOTES).read_text() == text
    assert NOTES not in tree.commits[0][0]
    assert (env.dry / PAGE).read_text().endswith("## Needs a note\n\nNone.\n")  # but it was read


def test_public_only_is_refused(env):
    env.add()
    cfg = WikiConfig(root=env.cfg.root, source="claude-box", state_dir=env.cfg.state_dir, public_only=True)
    assert env.run(cfg=cfg, tree=NoTree()) == 2


def test_missing_openpyxl(env, monkeypatch):
    env.add()
    monkeypatch.setitem(sys.modules, "openpyxl", None)
    assert env.run(tree=NoTree()) == 2
    assert "openpyxl is not installed; rerun wiki/install-laptop.sh" in env.err.getvalue()
    assert env.todos == []


def test_unreadable_state_counts_as_empty(env):
    env.add()
    env.cfg.state_dir.mkdir()
    env.state_file.write_text("[1")
    assert env.run() == 0
    assert len(env.lines()) == 1


def test_cli_parses():
    args = cli.build_parser().parse_args(["linkedin", "ingest", "--dry-run"])
    assert args.func is cli._cmd_linkedin
    assert (args.dry_run, args.retry_rejected, args.downloads) == (True, False, "~/Downloads")


def test_cli_end_to_end(env, monkeypatch, tmp_path):
    # real tree_for and cmd_add against the dry tree, so the wiring to both is exercised
    now = datetime.now(timezone.utc)
    env.add(now=now)
    env.add("AggregateAnalytics_a.xlsx", now=now, **BAD)
    monkeypatch.setenv("HERMES_WIKI_DRY_PUBLISH", "1")
    dry = env.cfg.state_dir / "dry"
    dry.mkdir(parents=True)
    (dry / "agent-todos.jsonl").write_text("")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"root": str(env.cfg.root), "source": "claude-laptop",
                                  "state_dir": str(env.cfg.state_dir)}))
    argv = ["linkedin", "ingest", "--downloads", str(env.downloads), "--config", str(config)]
    assert cli.main(argv) == 0
    assert (dry / PAGE).exists()
    (item,) = [json.loads(ln) for ln in (dry / "agent-todos.jsonl").read_text().splitlines()]
    assert item["project"] == "hermes-harness" and item["title"].startswith("LinkedIn export was not loaded")


def test_units():
    svc = (WIKI / "units" / "hermes-wiki-linkedin.service").read_text()
    tmr = (WIKI / "units" / "hermes-wiki-linkedin.timer").read_text()
    assert "ExecStart=%h/.local/bin/hermes-wiki linkedin ingest\n" in svc and "Type=oneshot" in svc
    assert "\nRestart=" not in svc
    assert "OnCalendar=hourly\n" in tmr and "Persistent=true\n" in tmr and "WantedBy=timers.target" in tmr


def test_installer():
    text = (WIKI / "install-laptop.sh").read_text()
    assert "--extra linkedin" in text
    assert "hermes-wiki-linkedin.service" in text and "hermes-wiki-linkedin.timer" in text
    assert "enable" not in text


def test_damaged_xml_is_rejected_and_the_good_file_still_lands(env):
    good = env.add()
    bad = env.downloads / "AggregateAnalytics_a.xlsx"
    with zipfile.ZipFile(good) as src, zipfile.ZipFile(bad, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            dst.writestr(name, data[:len(data) // 2] if name.endswith("sheet1.xml") else data)
    env.touch(bad)
    assert env.run() == 0
    assert len(env.lines()) == 1 and len(env.todos) == 1
    assert env.state()["rejected"] == {sha(bad): "not a readable xlsx file"}
