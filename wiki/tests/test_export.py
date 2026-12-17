import os

import pytest

from hermes_wiki import cli, indexes
from hermes_wiki.export import export_public
from wikifixture import build_wiki


def _src(tmp_path, **kw):
    return build_wiki(tmp_path / "src", **kw)


def _files(root):
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def test_export_excludes_private_and_unfrontmattered(tmp_path):
    src = _src(tmp_path)
    dest = tmp_path / "pub"
    n = export_public(src, dest, "h1", 1000)
    files = _files(dest.resolve())
    assert n == 3
    assert {"alpha.md", "beta.md", "nights/2026-09-25.md", "TAGS.md", "CONVENTIONS.md"} <= files
    assert "gamma.md" not in files and "delta.md" not in files
    assert not any(f.startswith("inbox/") or f.startswith(".git") for f in files)


def test_links_to_private_pages_become_text(tmp_path):
    src = _src(tmp_path)
    dest = tmp_path / "pub"
    export_public(src, dest, "h1", 1000)
    text = (dest / "alpha.md").read_text()
    assert "[[beta]]" in text
    assert "gamma" in text and "[[gamma" not in text


def test_link_variants_to_private_pages(tmp_path):
    src = _src(tmp_path, extra_pages={"epsilon": (
        "---\ntype: topic\ntags: [ops]\nupdated: 2026-10-01\n---\n"
        "See [[gamma#top]], [[delta|d]], [[beta#h]] and [[nope]].\n")})
    dest = tmp_path / "pub"
    export_public(src, dest, "h1", 1000)
    text = (dest / "epsilon.md").read_text()
    assert "See gamma, delta, [[beta#h]] and nope." in text


def test_swap_keeps_recent_exports(tmp_path):
    src = _src(tmp_path)
    dest = tmp_path / "dest"
    export_public(src, dest, "a", 1000)
    export_public(src, dest, "b", 2000)
    assert dest.resolve() == tmp_path / ".dest.2000"
    assert (tmp_path / ".dest.1000").exists()
    os.utime(tmp_path / ".dest.1000", (1000, 1000))
    os.utime(tmp_path / ".dest.2000", (2000, 2000))
    export_public(src, dest, "c", 1000 + 86401)
    assert not (tmp_path / ".dest.1000").exists()
    assert (tmp_path / ".dest.2000").exists()
    assert dest.resolve() == tmp_path / f".dest.{1000 + 86401}"


def test_same_second_gets_suffix(tmp_path):
    src = _src(tmp_path)
    dest = tmp_path / "dest"
    export_public(src, dest, "a", 1000)
    export_public(src, dest, "b", 1000)
    assert dest.resolve() == tmp_path / ".dest.1000-1"
    assert (tmp_path / ".dest.1000").exists()


def test_unchanged_head_is_a_no_op(tmp_path):
    src = _src(tmp_path)
    dest = tmp_path / "dest"
    export_public(src, dest, "a", 1000)
    first = dest.resolve()
    assert export_public(src, dest, "a", 2000) == -1
    assert dest.resolve() == first
    assert not (tmp_path / ".dest.2000").exists()


def test_refuses_real_directory(tmp_path):
    src = _src(tmp_path)
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "keep.txt").write_text("x")
    with pytest.raises(RuntimeError):
        export_public(src, dest, "a", 1000)
    assert (dest / "keep.txt").read_text() == "x"


def test_cli_export_public(tmp_path, monkeypatch):
    import subprocess

    src = _src(tmp_path)
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    subprocess.run(["git", "-C", str(src), "-c", "user.name=t", "-c", "user.email=t@t",
                    "commit", "-q", "--allow-empty", "-m", "c"], check=True)
    dest = tmp_path / "dest"
    rc = cli.main(["export-public", "--src", str(src), "--dest", str(dest),
                   "--config", str(tmp_path / "missing.json")])
    assert rc == 0
    assert (dest / "alpha.md").exists()
    assert (dest / ".source-head").read_text().strip() != ""


def test_retention_counts_from_retirement(tmp_path):
    src = _src(tmp_path)
    dest = tmp_path / "dest"
    export_public(src, dest, "h1", 1000)
    os.utime(tmp_path / ".dest.1000", (1000, 1000))
    export_public(src, dest, "h2", 1000 + 200000)
    assert (tmp_path / ".dest.1000").exists()
    export_public(src, dest, "h3", 1000 + 200000 + 86401)
    assert not (tmp_path / ".dest.1000").exists()
    assert (tmp_path / ".dest.201000").exists()


def test_cli_export_public_git_failure(tmp_path, capsys):
    src = _src(tmp_path)
    rc = cli.main(["export-public", "--src", str(src), "--dest", str(tmp_path / "d")])
    assert rc == 2
    err = capsys.readouterr().err
    assert "hermes-wiki" in err and "Traceback" not in err


from test_schema import LEAKY_FRONTMATTER  # noqa: E402


def test_leaky_tag_spellings_not_exported(tmp_path):
    extra = {f"leak-{n}": f"---\n{fm}---\nsecret-{n} body\n" for n, fm in LEAKY_FRONTMATTER.items()}
    extra["ok-list"] = "---\ntype: topic\ntags: [hermes, cost]\n---\nok list\n"
    extra["ok-str"] = '---\ntype: topic\ntags: "hermes"\n---\nok str\n'
    src = _src(tmp_path, extra_pages=extra)
    dest = tmp_path / "pub"
    export_public(src, dest, "h1", 1000)
    files = _files(dest.resolve())
    assert {"ok-list.md", "ok-str.md"} <= files
    assert not [f for f in files if f.startswith("leak-")]
    text = "".join((dest / f).read_text() for f in files)
    assert "secret-" not in text and "[[leak-" not in text


def test_filter_version_change_forces_rebuild(tmp_path, monkeypatch):
    from hermes_wiki import export as export_mod
    src = _src(tmp_path)
    dest = tmp_path / "dest"
    export_public(src, dest, "a", 1000)
    assert (dest / ".source-head").read_text().split() == ["a", export_mod.FILTER_VERSION]
    assert export_public(src, dest, "a", 1500) == -1
    monkeypatch.setattr(export_mod, "FILTER_VERSION", "filter-v999")
    assert export_public(src, dest, "a", 2000) == 3
    assert dest.resolve().name == ".dest.2000"


def test_export_made_before_filter_version_is_rebuilt(tmp_path):
    # An export written by the old code holds only the head; the same head must not skip the rebuild.
    src = _src(tmp_path)
    old = tmp_path / ".dest.500"
    old.mkdir()
    (old / ".source-head").write_text("a\n")
    (old / "leak.md").write_text("old filter output\n")
    os.symlink(old.name, tmp_path / "dest")
    assert export_public(src, tmp_path / "dest", "a", 1000) == 3
    assert not (tmp_path / "dest" / "leak.md").exists()


def test_symlinked_pages_not_listed_or_exported(tmp_path):
    from hermes_wiki.pages import iter_pages
    src = _src(tmp_path)
    outside = tmp_path / "outside"
    (outside / "sub").mkdir(parents=True)
    (outside / "secret.md").write_text("---\ntype: topic\ntags: [hermes]\n---\nfile-link-secret\n")
    (outside / "sub" / "deep.md").write_text("---\ntype: topic\ntags: [hermes]\n---\ndir-link-secret\n")
    (src / "linked.md").symlink_to(outside / "secret.md")
    (src / "linkdir").symlink_to(outside / "sub", target_is_directory=True)
    names = {p.name for p in iter_pages(src)}
    assert "alpha" in names
    assert not [n for n in names if n.startswith("link")]
    dest = tmp_path / "pub"
    export_public(src, dest, "h1", 1000)
    files = _files(dest.resolve())
    assert not [f for f in files if f.startswith("link")]
    text = "".join((dest / f).read_text() for f in files)
    assert "link-secret" not in text


from test_schema import DIFFERENT_WORD_FRONTMATTER, WRONG_KEY_FRONTMATTER  # noqa: E402


def test_wrong_key_and_different_word_pages_not_exported(tmp_path):
    cases = {**WRONG_KEY_FRONTMATTER, **DIFFERENT_WORD_FRONTMATTER}
    extra = {f"leak-{n}": f"---\n{fm}---\nsecret-{n} body\n" for n, fm in cases.items()}
    extra["ok"] = "---\ntype: topic\ntags: [hermes, cost]\n---\nok page\n"
    extra["ok-untagged"] = "---\ntype: topic\ntags: []\n---\nok untagged\n"
    src = _src(tmp_path, extra_pages=extra)
    dest = tmp_path / "pub"
    export_public(src, dest, "h1", 1000)
    files = _files(dest.resolve())
    assert {"ok.md", "ok-untagged.md"} <= files
    assert not [f for f in files if f.startswith("leak-")]
    text = "".join((dest / f).read_text() for f in files)
    assert "secret-" not in text and "[[leak-" not in text


def test_tag_missing_from_tags_md_not_exported(tmp_path):
    src = _src(tmp_path, extra_pages={"stray": "---\ntype: topic\ntags: [hermes, newtag]\n---\nstray\n"})
    dest = tmp_path / "pub"
    export_public(src, dest, "h1", 1000)
    files = _files(dest.resolve())
    assert "stray.md" not in files and "alpha.md" in files


@pytest.mark.parametrize("tags_md", [None, "", "# Tags\n\nno tag lines here\n"])
def test_missing_or_empty_tags_md_fails_closed(tmp_path, tags_md):
    src = _src(tmp_path, extra_pages={"untagged": "---\ntype: topic\ntags: []\n---\nuntagged\n"})
    if tags_md is None:
        (src / "TAGS.md").unlink()
    else:
        (src / "TAGS.md").write_text(tags_md)
    dest = tmp_path / "pub"
    assert export_public(src, dest, "h1", 1000) == 1
    files = _files(dest.resolve())
    assert "untagged.md" in files
    assert not {"alpha.md", "beta.md", "nights/2026-09-25.md"} & files


def test_filter_version_is_v5():
    from hermes_wiki import export as export_mod
    assert export_mod.FILTER_VERSION == "filter-v5"


def test_v2_export_is_rebuilt_by_v3(tmp_path):
    # A v2 export of the same head may hold pages the v3 filter hides; it must not be kept.
    src = _src(tmp_path, extra_pages={"labelled": "---\ntype: topic\nlabels: [health]\n---\nsecret\n"})
    old = tmp_path / ".dest.500"
    old.mkdir()
    (old / ".source-head").write_text("a filter-v2\n")
    (old / "labelled.md").write_text("v2 output\n")
    os.symlink(old.name, tmp_path / "dest")
    assert export_public(src, tmp_path / "dest", "a", 1000) == 3
    assert not (tmp_path / "dest" / "labelled.md").exists()


@pytest.mark.parametrize("infra", ["TAGS", "CONVENTIONS", "index"])
def test_symlinked_infra_file_not_exported(tmp_path, infra):
    # git checks symlinks out, so a wiki file can point at a private page or any host file.
    src = _src(tmp_path)
    outside = tmp_path / "outside.md"
    outside.write_text("# Leak\n- [[alpha]] PRIVATE-MARK\n- hermes — PRIVATE-MARK\n")
    (src / f"{infra}.md").unlink()
    (src / f"{infra}.md").symlink_to(outside)
    dest = tmp_path / "pub"
    export_public(src, dest, "h1", 1000)
    root = dest.resolve()
    leaked = [f for f in _files(root) if "PRIVATE-MARK" in (root / f).read_text()]
    assert leaked == []


def test_symlinked_tags_md_fails_closed(tmp_path):
    src = _src(tmp_path)
    real = tmp_path / "tags-elsewhere.md"
    real.write_text((src / "TAGS.md").read_text())
    (src / "TAGS.md").unlink()
    (src / "TAGS.md").symlink_to(real)
    dest = tmp_path / "pub"
    assert export_public(src, dest, "h1", 1000) == 0


def test_conventions_links_to_private_pages_become_text(tmp_path):
    src = _src(tmp_path)
    (src / "CONVENTIONS.md").write_text("# Conventions\n\nSee [[gamma]] and [[alpha]].\n")
    dest = tmp_path / "pub"
    export_public(src, dest, "h1", 1000)
    text = (dest / "CONVENTIONS.md").read_text()
    assert "[[gamma]]" not in text and "gamma" in text and "[[alpha]]" in text


def test_v3_export_is_rebuilt_by_v4(tmp_path):
    # A v3 export of the same head may hold a symlinked infra file's target; it must not be kept.
    src = _src(tmp_path)
    old = tmp_path / ".dest.500"
    old.mkdir()
    (old / ".source-head").write_text("a filter-v3\n")
    (old / "CONVENTIONS.md").write_text("v3 output\n")
    os.symlink(old.name, tmp_path / "dest")
    assert export_public(src, tmp_path / "dest", "a", 1000) == 3
    assert (tmp_path / "dest" / "CONVENTIONS.md").read_text() != "v3 output\n"


def test_infra_symlink_to_private_page_inside_wiki_not_exported(tmp_path):
    src = _src(tmp_path)
    (src / "CONVENTIONS.md").unlink()
    (src / "CONVENTIONS.md").symlink_to("gamma.md")
    dest = tmp_path / "pub"
    export_public(src, dest, "h1", 1000)
    assert not (dest / "CONVENTIONS.md").exists()


def _todo_wiki(tmp_path, page_transform=lambda s: s):
    from datetime import date

    from hermes_wiki import todopage
    from hermes_wiki.todorecords import Record, dumps

    src = _src(tmp_path)
    rec = Record(id="abc123", title="Private todo", details=[], project="unsorted",
                 created="2026-11-19", source="laptop")
    (src / "agent-todos.jsonl").write_text(dumps([rec]), encoding="utf-8")
    (src / "agent-todos.md").write_text(
        page_transform(todopage.render([rec], date(2026, 11, 19))), encoding="utf-8")
    return src


def test_export_excludes_agent_todo_files(tmp_path):
    src = _todo_wiki(tmp_path)
    dest = tmp_path / "pub"
    export_public(src, dest, "h1", 1000)
    files = _files(dest.resolve())
    assert "alpha.md" in files  # the export ran and kept a public page
    assert "agent-todos.md" not in files and "agent-todos.jsonl" not in files
    assert "Private todo" not in "".join(p.read_text() for p in dest.resolve().rglob("*") if p.is_file())
    # catches: a page frontmatter without the private `people` tag, or a jsonl export


def test_export_pin_fails_when_page_loses_private_tag(tmp_path):
    src = _todo_wiki(tmp_path, lambda s: s.replace("tags: [people]", "tags: [ops]"))
    dest = tmp_path / "pub"
    export_public(src, dest, "h1", 1000)
    assert "agent-todos.md" in _files(dest.resolve())  # control: the pin above does discriminate


def _indexed_src(tmp_path, **kw):
    src = _src(tmp_path, extra_tags={"finance": "money"}, extra_pages={
        "secretpage": "---\ntype: topic\ntags: [cost, finance]\nsummary: SECRET-SUMMARY\nupdated: 2026-10-01\n---\nBody.\n"},
        **kw)
    indexes.generate(src)
    return src


def test_export_indexes_hold_public_pages_only(tmp_path):
    src = _indexed_src(tmp_path)
    assert (src / "indexes" / "index-finance.md").exists()  # the source index is not public
    dest = tmp_path / "pub"
    export_public(src, dest, "h1", 1000)
    files = _files(dest)
    assert {"index.md", "indexes/index-cost.md"} <= files
    assert not {"indexes/index-finance.md", "indexes/index-people.md"} & files
    for rel in files:
        if rel == "index.md" or rel.startswith("indexes/"):
            text = (dest / rel).read_text()
            assert not any(w in text for w in ("secretpage", "gamma", "SECRET-SUMMARY")), rel
    assert "[[index-cost]] (2)" in (dest / "index.md").read_text()


def test_link_to_a_generated_index_becomes_text(tmp_path):
    src = _indexed_src(tmp_path, unindexed={
        "linker": "---\ntype: topic\ntags: [cost]\nupdated: 2026-10-01\n---\nSee [[index-people]] here.\n"})
    dest = tmp_path / "pub"
    export_public(src, dest, "h1", 1000)
    text = (dest / "linker.md").read_text()
    assert "See index-people here." in text and "[[index-people]]" not in text


def test_v4_export_is_rebuilt_by_v5(tmp_path):
    src = _src(tmp_path)
    old = tmp_path / ".dest.500"
    old.mkdir()
    (old / ".source-head").write_text("a filter-v4\n")
    (old / "CONVENTIONS.md").write_text("v4 output\n")
    os.symlink(old.name, tmp_path / "dest")
    assert export_public(src, tmp_path / "dest", "a", 1000) == 3
    assert (tmp_path / "dest" / "CONVENTIONS.md").read_text() != "v4 output\n"


def test_hand_written_index_is_ignored(tmp_path):
    src = _src(tmp_path)  # never generated: the export still builds its own indexes
    (src / "index.md").write_text("Hand-written HAND-PROSE about alpha.\n- [[alpha]] — a\n")
    dest = tmp_path / "pub"
    export_public(src, dest, "h1", 1000)
    text = (dest / "index.md").read_text()
    assert "HAND-PROSE" not in text and "[[index-cost]] (2)" in text
    assert (dest / "indexes" / "index-cost.md").exists()


def _page(name, summary):
    return (f"---\ntype: topic\ntags: [cost]\nsummary: {summary}\nupdated: 2026-10-01\n---\nBody.\n")


def test_summary_linking_to_a_hidden_page_is_withheld(tmp_path):
    src = _src(tmp_path, extra_pages={
        "pub1": _page("pub1", "Plan agreed with [[gamma]]"),
        "pub2": _page("pub2", "Plan agreed with [[gamma|ALIAS-SECRET]]"),
        "pub3": _page("pub3", "Builds on [[beta]]"),
        "pub4": "---\ntype: topic\ntags: [cost]\nsummary: [a, b]\nupdated: 2026-10-01\n---\nBody.\n"})
    dest = tmp_path / "pub"
    export_public(src, dest, "h1", 1000)
    text = (dest / "indexes" / "index-cost.md").read_text()
    assert "- [[pub1]] — (no summary yet)" in text
    assert "- [[pub2]] — (no summary yet)" in text
    assert "- [[pub3]] — Builds on beta" in text
    for rel in _files(dest):
        body = (dest / rel).read_text()
        assert "ALIAS-SECRET" not in body, rel
        if rel.startswith("indexes/") or rel == "index.md":
            assert "gamma" not in body, rel


def test_tag_description_linking_to_a_hidden_page_is_withheld(tmp_path):
    src = _src(tmp_path)
    tags = (src / "TAGS.md").read_text().replace("spend and budgets", "spend on [[gamma|ALIAS-SECRET]]")
    (src / "TAGS.md").write_text(tags)
    dest = tmp_path / "pub"
    export_public(src, dest, "h1", 1000)
    front = (dest / "index.md").read_text()
    assert "ALIAS-SECRET" not in front and "gamma" not in front
    assert "[[index-cost]] (2)" in front
