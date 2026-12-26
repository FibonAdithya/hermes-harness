"""Tests for droplet/wiki-git-sync.sh, using real git against a bare origin."""
import os
import subprocess
from pathlib import Path

import pytest

from hermes_wiki import indexes
from wikifixture import build_wiki

WIKI_PKG = Path(__file__).resolve().parents[1]
SCRIPT = Path(__file__).resolve().parents[2] / "droplet" / "wiki-git-sync.sh"


@pytest.fixture
def env(tmp_path):
    e = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path / "home"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    (tmp_path / "home").mkdir()
    return e


def git(cwd, env, *args):
    r = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def repos(tmp_path, env):
    origin = tmp_path / "origin.git"
    git(tmp_path, env, "init", "-q", "--bare", "-b", "main", str(origin))
    seed = tmp_path / "seed"
    git(tmp_path, env, "init", "-q", "-b", "main", str(seed))
    (seed / "alpha.md").write_text("one\ntwo\nthree\n")
    git(seed, env, "add", "alpha.md")
    git(seed, env, "commit", "-q", "-m", "init")
    git(seed, env, "push", "-q", str(origin), "main")
    droplet, outside = tmp_path / "droplet", tmp_path / "outside"
    for d in (droplet, outside):
        git(tmp_path, env, "clone", "-q", "-b", "main", str(origin), str(d))
    return origin, droplet, outside


def run(droplet, env):
    return subprocess.run(
        ["bash", str(SCRIPT), str(droplet)], env=env, capture_output=True, text=True
    )


def outside_push(outside, env, relpath, text, msg="outside"):
    p = outside / relpath
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    git(outside, env, "add", relpath)
    git(outside, env, "commit", "-q", "-m", msg)
    git(outside, env, "push", "-q", "origin", "HEAD:main")


def test_outside_note_and_local_edit_both_land_linear(repos, env):
    origin, droplet, outside = repos
    outside_push(outside, env, "inbox/claude-laptop/n.md", "note\n")
    (droplet / "alpha.md").write_text("one\ntwo\nthree\nfour\n")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "pushed"
    files = git(origin, env, "ls-tree", "-r", "--name-only", "main").splitlines()
    assert "inbox/claude-laptop/n.md" in files
    assert git(origin, env, "show", "main:alpha.md").endswith("four")
    assert git(origin, env, "rev-list", "--merges", "main") == ""


def test_untracked_and_unstaged_work_survives(repos, env):
    origin, droplet, outside = repos
    outside_push(outside, env, "inbox/claude-laptop/n.md", "note\n")
    (droplet / "new-page.md").write_text("fresh\n")
    (droplet / "alpha.md").write_text("ONE\ntwo\nthree\n")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    files = git(origin, env, "ls-tree", "-r", "--name-only", "main").splitlines()
    assert "new-page.md" in files and "inbox/claude-laptop/n.md" in files
    assert git(origin, env, "show", "main:alpha.md").startswith("ONE")


def test_conflict_aborts_without_push(repos, env):
    origin, droplet, outside = repos
    outside_push(outside, env, "alpha.md", "one\nOUTSIDE\nthree\n")
    outside_sha = git(outside, env, "rev-parse", "HEAD")
    (droplet / "alpha.md").write_text("one\nDROPLET\nthree\n")
    r = run(droplet, env)
    assert r.returncode == 3
    assert "FATAL: rebase conflict" in r.stderr
    assert git(origin, env, "rev-parse", "main") == outside_sha
    gd = droplet / ".git"
    assert not (gd / "rebase-merge").exists()
    assert not (gd / "rebase-apply").exists()
    assert "wiki: auto-snapshot" in git(droplet, env, "log", "--format=%s")


def test_nothing_to_do(repos, env):
    _, droplet, _ = repos
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "no changes"


def test_pulls_even_without_local_changes(repos, env):
    _, droplet, outside = repos
    outside_push(outside, env, "inbox/claude-laptop/n.md", "note\n")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert (droplet / "inbox/claude-laptop/n.md").exists()
    assert r.stdout.strip() == "no changes"


def test_rebase_in_progress_leaves_work_alone(repos, env):
    # The owner is resolving a conflict by hand when the timer fires: the run must not
    # commit conflict markers or abort the owner's rebase (which would drop the new page).
    origin, droplet, outside = repos
    outside_push(outside, env, "alpha.md", "one\nOUTSIDE\nthree\n")
    outside_sha = git(outside, env, "rev-parse", "HEAD")
    (droplet / "alpha.md").write_text("one\nDROPLET\nthree\n")
    git(droplet, env, "commit", "-qam", "local")
    stuck = subprocess.run(["git", "pull", "-q", "--rebase", "origin", "main"], cwd=droplet,
                           env=env, capture_output=True, text=True)
    assert stuck.returncode != 0
    (droplet / "new-page.md").write_text("fresh\n")
    r = run(droplet, env)
    assert r.returncode == 3
    assert "in progress" in r.stderr
    assert (droplet / "new-page.md").exists()
    assert (droplet / ".git" / "rebase-merge").exists() or (droplet / ".git" / "rebase-apply").exists()
    assert "auto-snapshot" not in git(droplet, env, "log", "--all", "--format=%s")
    assert git(origin, env, "rev-parse", "main") == outside_sha


def test_pull_failure_is_not_called_a_conflict(repos, env, tmp_path):
    origin, droplet, _ = repos
    git(droplet, env, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    (droplet / "alpha.md").write_text("one\ntwo\nthree\nfour\n")
    r = run(droplet, env)
    assert r.returncode == 1
    assert "FATAL: pull failed" in r.stderr
    assert "conflict" not in r.stderr


def test_sync_discards_local_todo_edits(repos, env):
    origin, droplet, outside = repos
    outside_push(outside, env, "agent-todos.md", "generated\n")
    git(droplet, env, "pull", "-q", "origin", "main")
    (droplet / "agent-todos.md").write_text("local owner edit\n")
    (droplet / "alpha.md").write_text("one\ntwo\nthree\nfour\n")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert "discarded local edit to agent-todos.md" in r.stderr
    assert git(origin, env, "show", "main:alpha.md").endswith("four")
    assert git(origin, env, "show", "main:agent-todos.md") == "generated"
    assert (droplet / "agent-todos.md").read_text() == "generated\n"
    # catches: discarding every local edit, or discarding none of the todo edit


def test_sync_restores_locally_deleted_todo_file(repos, env):
    origin, droplet, outside = repos
    outside_push(outside, env, "agent-todos.jsonl", "{}\n")
    git(droplet, env, "pull", "-q", "origin", "main")
    (droplet / "agent-todos.jsonl").unlink()
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert "discarded local edit to agent-todos.jsonl" in r.stderr
    assert git(origin, env, "show", "main:agent-todos.jsonl") == "{}"
    assert (droplet / "agent-todos.jsonl").exists()
    # catches: a guard that only handles modified files and pushes the deletion


def test_sync_untracked_todo_paths_ok(repos, env):
    origin, droplet, outside = repos
    (droplet / "alpha.md").write_text("one\ntwo\nthree\nfour\n")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "pushed"
    # catches: set -e dying when git ls-files --error-unmatch fails on untracked paths


def test_sync_untracked_todo_file_is_removed_not_pushed(repos, env):
    origin, droplet, outside = repos
    (droplet / "agent-todos.jsonl").write_text('{"id": "forged"}\n')
    (droplet / "alpha.md").write_text("one\ntwo\nthree\nfour\n")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert "removed local agent-todos.jsonl; only the todo commands write it" in r.stderr
    assert git(origin, env, "ls-tree", "--name-only", "main") == "alpha.md"
    assert not (droplet / "agent-todos.jsonl").exists()
    # catches: git add -A snapshotting a locally created todo file and pushing it


def test_sync_staged_new_todo_file_is_removed_not_pushed(repos, env):
    origin, droplet, outside = repos
    (droplet / "agent-todos.md").write_text("new\n")
    git(droplet, env, "add", "agent-todos.md")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert "removed local agent-todos.md; only the todo commands write it" in r.stderr
    assert git(origin, env, "ls-tree", "--name-only", "main") == "alpha.md"
    assert not (droplet / "agent-todos.md").exists()
    assert git(droplet, env, "status", "--porcelain") == ""
    # catches: a staged-new todo file skipped by the guard and then pushed by the snapshot


def test_sync_restores_tracked_and_removes_untracked_in_one_run(repos, env):
    origin, droplet, outside = repos
    outside_push(outside, env, "agent-todos.md", "generated\n")
    git(droplet, env, "pull", "-q", "origin", "main")
    (droplet / "agent-todos.md").write_text("local edit\n")
    (droplet / "agent-todos.jsonl").write_text("{}\n")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert "discarded local edit to agent-todos.md" in r.stderr
    assert "removed local agent-todos.jsonl" in r.stderr
    assert git(origin, env, "show", "main:agent-todos.md") == "generated"
    assert (droplet / "agent-todos.md").read_text() == "generated\n"
    assert "agent-todos.jsonl" not in git(origin, env, "ls-tree", "--name-only", "main")
    # catches: the new removal branch also deleting a tracked generated file instead of restoring it


# --- generated indexes -------------------------------------------------------------------


def page_text(summary=None, tags="ops"):
    fm = f"type: topic\ntags: [{tags}]\nupdated: 2026-12-01\n"
    if summary:
        fm += f"summary: {summary}\n"
    return f"---\n{fm}---\nBody.\n"


@pytest.fixture
def indexed(tmp_path, env):
    """Like `repos`, but origin holds a wiki that has been through indexes.generate."""
    env["PYTHONPATH"] = str(WIKI_PKG)
    origin = tmp_path / "origin.git"
    git(tmp_path, env, "init", "-q", "--bare", "-b", "main", str(origin))
    seed = tmp_path / "seed"
    git(tmp_path, env, "init", "-q", "-b", "main", str(seed))
    build_wiki(seed)
    indexes.generate(seed)
    git(seed, env, "add", "index.md", "indexes", "TAGS.md", "CONVENTIONS.md", "inbox", "alpha.md",
        "beta.md", "gamma.md", "delta.md", "nights")
    git(seed, env, "commit", "-q", "-m", "init")
    git(seed, env, "push", "-q", str(origin), "main")
    droplet, outside = tmp_path / "droplet", tmp_path / "outside"
    for d in (droplet, outside):
        git(tmp_path, env, "clone", "-q", "-b", "main", str(origin), str(d))
    return origin, droplet, outside


def test_truncated_index_is_rebuilt(indexed, env):
    origin, droplet, _ = indexed
    before = git(origin, env, "rev-parse", "main")
    whole = (droplet / "index.md").read_text()
    sub = (droplet / "indexes/index-cost.md").read_text()
    (droplet / "index.md").write_text("".join(whole.splitlines(True)[:2]))
    (droplet / "indexes/index-cost.md").unlink()
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert "discarded local edits" in r.stderr
    assert (droplet / "index.md").read_text() == whole
    assert (droplet / "indexes/index-cost.md").read_text() == sub
    assert git(origin, env, "rev-parse", "main") == before
    # catches: no restore step


def test_new_page_is_indexed_in_the_same_run(indexed, env):
    origin, droplet, _ = indexed
    (droplet / "fresh.md").write_text(page_text("Fresh page about ops."))
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert "- [[fresh]] — Fresh page about ops." in git(origin, env, "show", "main:indexes/index-ops.md")
    assert git(origin, env, "log", "-1", "--format=%s", "main") == "wiki: regenerate indexes"
    # catches: no generate step, or one before the snapshot


def test_outside_page_is_indexed(indexed, env):
    origin, droplet, outside = indexed
    outside_push(outside, env, "far.md", page_text("Far page."))
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert "- [[far]] — Far page." in git(origin, env, "show", "main:indexes/index-ops.md")
    # catches: generating before the pull


def test_old_style_page_is_kept(indexed, env):
    origin, droplet, _ = indexed
    (droplet / "old.md").write_text(page_text())
    with open(droplet / "index.md", "a") as f:
        f.write("- [[old]] — hand-written line\n")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert "old.md" in git(origin, env, "ls-tree", "--name-only", "main")
    assert "- [[old]] — (no summary yet)" in git(origin, env, "show", "main:indexes/index-ops.md")
    assert "hand-written line" not in git(origin, env, "show", "main:index.md")
    # catches: losing the page along with the line


def test_page_saved_in_indexes_is_kept(indexed, env):
    origin, droplet, _ = indexed
    (droplet / "indexes/foo.md").write_text(page_text())
    (droplet / "indexes/index-zzz.md").write_text("forged\n")
    (droplet / "indexes/index-yyy.md").write_text("forged\n")
    git(droplet, env, "add", "indexes/index-yyy.md")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    files = git(origin, env, "ls-tree", "--name-only", "main", "indexes/").splitlines()
    assert "indexes/foo.md" in files
    assert "indexes/index-zzz.md" not in files and "indexes/index-yyy.md" not in files
    # catches: cleaning all of indexes/


def test_without_indexes_nothing_is_generated(repos, env):
    origin, droplet, _ = repos
    (droplet / "index.md").write_text("- [[alpha]]\n")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert git(origin, env, "show", "main:index.md") == "- [[alpha]]"
    assert "indexes" not in git(origin, env, "ls-tree", "--name-only", "main").splitlines()
    assert not (droplet / "indexes").exists()
    # catches: removing the gate


def test_failing_generator_still_pushes_pages(indexed, env):
    origin, droplet, outside = indexed
    git(outside, env, "rm", "-q", "TAGS.md")
    git(outside, env, "commit", "-q", "-m", "drop tags")
    git(outside, env, "push", "-q", "origin", "HEAD:main")
    before_index = git(origin, env, "show", "main:index.md")
    before_sub = git(origin, env, "show", "main:indexes/index-cost.md")
    (droplet / "alpha.md").write_text("edited on the droplet\n")
    r = run(droplet, env)
    assert r.returncode == 1
    assert "FATAL: index generation failed" in r.stderr
    assert "TAGS.md" in r.stderr
    assert git(origin, env, "show", "main:alpha.md") == "edited on the droplet"
    assert git(origin, env, "show", "main:index.md") == before_index
    assert git(origin, env, "show", "main:indexes/index-cost.md") == before_sub
    # catches: failing before the push; hiding the error


def test_undo_switches_the_generator_off(indexed, env):
    origin, droplet, outside = indexed
    git(outside, env, "rm", "-q", "-r", "indexes")
    (outside / "index.md").write_text("# hand-written\n- [[alpha]]\n")
    git(outside, env, "add", "index.md")
    git(outside, env, "commit", "-q", "-m", "undo")
    git(outside, env, "push", "-q", "origin", "HEAD:main")
    for _ in range(2):
        r = run(droplet, env)
        assert r.returncode == 0, r.stderr
    assert git(origin, env, "show", "main:index.md") == "# hand-written\n- [[alpha]]"
    assert "indexes" not in git(origin, env, "ls-tree", "--name-only", "main").splitlines()
    assert not (droplet / "indexes").exists()
    # catches: a gate that uses the HEAD from before the pull


# --- names that only look generated ---------------------------------------------------------


def test_pages_named_like_subindexes_but_not_generated_are_kept(indexed, env):
    origin, droplet, outside = indexed
    outside_push(outside, env, "indexes/index-My_Notes.md", "tracked\n")
    git(droplet, env, "pull", "-q", "origin", "main")
    (droplet / "indexes/index-My_Notes.md").write_text("tracked, edited\n")
    (droplet / "indexes/index-café.md").write_text("cafe\n")
    (droplet / "indexes/index-2026.10.md").write_text("dots\n")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert git(origin, env, "show", "main:indexes/index-My_Notes.md") == "tracked, edited"
    assert git(origin, env, "show", "main:indexes/index-café.md") == "cafe"
    assert git(origin, env, "show", "main:indexes/index-2026.10.md") == "dots"
    # catches: a discard pathspec wider than the generated-name rule


def test_page_moved_to_an_index_looking_name_is_kept(indexed, env):
    origin, droplet, _ = indexed
    git(droplet, env, "mv", "alpha.md", "indexes/index-Alpha.md")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert "Alpha covers the deploy pipeline." in git(origin, env, "show", "main:indexes/index-Alpha.md")
    # catches: a wide pathspec that reverts the staged rename and loses the page


def test_symlinked_index_and_indexes_dir_are_replaced_by_real_files(indexed, env, tmp_path):
    origin, droplet, _ = indexed
    (droplet / "index.md").unlink()
    (droplet / "index.md").symlink_to("alpha.md")
    pages = tmp_path / "elsewhere"
    pages.mkdir()
    for f in (droplet / "indexes").iterdir():
        f.rename(pages / f.name)
    (droplet / "indexes").rmdir()
    (droplet / "indexes").symlink_to(pages)
    (droplet / "fresh.md").write_text(page_text("Fresh."))
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    tree = git(origin, env, "ls-tree", "-r", "main").splitlines()
    modes = {line.split("\t")[1]: line.split()[0] for line in tree}
    assert modes["index.md"] == "100644"
    assert all(m == "100644" for n, m in modes.items() if n.startswith("indexes/"))
    assert {"alpha.md", "fresh.md"} <= set(modes)
    # guards: a symlink standing in for a generated path never reaches origin or costs a page


def test_failed_push_of_indexes_is_repaired_by_the_next_run(indexed, env):
    origin, droplet, outside = indexed
    hook = origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    (droplet / "fresh.md").write_text(page_text("Fresh."))
    assert run(droplet, env).returncode == 1
    hook.unlink()
    outside_push(outside, env, "far.md", page_text("Far."))
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    files = git(origin, env, "ls-tree", "--name-only", "main").splitlines()
    assert "fresh.md" in files and "far.md" in files
    sub = git(origin, env, "show", "main:indexes/index-ops.md")
    assert "[[fresh]] — Fresh." in sub and "[[far]] — Far." in sub
    # guards: a push that fails once leaves no state the next run trips over


def test_forged_subindex_is_not_pushed_when_generation_fails(indexed, env):
    # With a working generator an untracked subindex is deleted as stale anyway, so the
    # removal in the discard step only shows when generation fails.
    origin, droplet, outside = indexed
    git(outside, env, "rm", "-q", "TAGS.md")
    git(outside, env, "commit", "-q", "-m", "drop tags")
    git(outside, env, "push", "-q", "origin", "HEAD:main")
    (droplet / "indexes/index-forged.md").write_text("forged\n")
    (droplet / "indexes/index-staged.md").write_text("forged\n")
    git(droplet, env, "add", "indexes/index-staged.md")
    assert run(droplet, env).returncode == 1
    files = git(origin, env, "ls-tree", "--name-only", "main", "indexes/").splitlines()
    assert "indexes/index-forged.md" not in files and "indexes/index-staged.md" not in files
    # catches: dropping the removal of matching files that HEAD lacks


GENERATED_LINKEDIN = ["linkedin/snapshots-2026.jsonl", "linkedin/performance.md"]


def _with_linkedin(repos, env, relpath, text="from ingest\n"):
    origin, droplet, outside = repos
    outside_push(outside, env, relpath, text)
    git(droplet, env, "pull", "-q", "origin", "main")
    return origin, droplet, outside


@pytest.mark.parametrize("relpath", GENERATED_LINKEDIN)
def test_local_linkedin_edit_is_discarded(repos, env, relpath):
    origin, droplet, _ = _with_linkedin(repos, env, relpath)
    (droplet / relpath).write_text("edited on the droplet\n")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert git(origin, env, "show", f"main:{relpath}") == "from ingest"
    assert (droplet / relpath).read_text() == "from ingest\n"
    assert f"discarded local edit to {relpath}" in r.stderr


@pytest.mark.parametrize("relpath", GENERATED_LINKEDIN)
def test_local_linkedin_deletion_is_undone(repos, env, relpath):
    origin, droplet, _ = _with_linkedin(repos, env, relpath)
    (droplet / relpath).unlink()
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert git(origin, env, "show", f"main:{relpath}") == "from ingest"


def test_local_linkedin_deletion_that_is_staged_is_undone(repos, env):
    origin, droplet, _ = _with_linkedin(repos, env, "linkedin/performance.md")
    git(droplet, env, "rm", "-q", "linkedin/performance.md")  # now in HEAD only
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert git(origin, env, "show", "main:linkedin/performance.md") == "from ingest"


@pytest.mark.parametrize("relpath", GENERATED_LINKEDIN)
def test_local_linkedin_file_not_in_head_is_removed(repos, env, relpath):
    origin, droplet, _ = repos
    (droplet / "linkedin").mkdir()
    (droplet / relpath).write_text("made on the droplet\n")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert not (droplet / relpath).exists()
    assert relpath not in git(origin, env, "ls-tree", "-r", "--name-only", "main").splitlines()
    assert f"removed local {relpath}; only hermes-wiki linkedin writes it" in r.stderr


@pytest.mark.parametrize("relpath", GENERATED_LINKEDIN)
def test_local_linkedin_edit_does_not_conflict_with_an_ingest(repos, env, relpath):
    origin, droplet, outside = _with_linkedin(repos, env, relpath)
    outside_push(outside, env, relpath, "second ingest\n")
    (droplet / relpath).write_text("edited on the droplet\n")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert git(origin, env, "show", f"main:{relpath}") == "second ingest"
    assert (droplet / relpath).read_text() == "second ingest\n"


@pytest.mark.parametrize("relpath", ["linkedin/post-notes.md", "linkedin/snapshots-notes.md",
                                     "linkedin/snapshots-notes.jsonl"])
def test_other_linkedin_files_are_pushed(repos, env, relpath):
    origin, droplet, _ = _with_linkedin(repos, env, relpath)
    (droplet / relpath).write_text("edited on the droplet\n")
    r = run(droplet, env)
    assert r.returncode == 0, r.stderr
    assert git(origin, env, "show", f"main:{relpath}") == "edited on the droplet"
