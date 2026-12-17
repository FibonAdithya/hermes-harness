import os
from pathlib import Path

import pytest

from hermes_wiki import cli, indexes, schema
from hermes_wiki.pages import Page, iter_pages
from wikifixture import build_wiki

BANNER = "<!-- Generated from page frontmatter. Edits are lost; change the page's summary or tags instead. -->"


def snapshot(root: Path) -> dict:
    out = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for n in dirnames + filenames:
            p = Path(dirpath) / n
            rel = p.relative_to(root).as_posix()
            if p.is_symlink():
                out[rel] = ("link", os.readlink(p))
            elif p.is_file():
                out[rel] = p.read_bytes()
    return out


def make(tmp_path, **kw):
    return build_wiki(tmp_path / "wiki", **kw)


def built(root):
    return indexes.build(iter_pages(root), schema.tag_descriptions(root))


def test_type_order_covers_every_type():
    assert set(indexes.TYPE_ORDER) == schema.PAGE_TYPES
    assert len(indexes.TYPE_ORDER) == len(schema.PAGE_TYPES)


def test_exact_output(tmp_path):
    root = make(tmp_path, extra_tags={"nodesc": ""})
    out = built(root)
    assert out["index.md"] == (
        "# Hermes Wiki — Index\n" + BANNER + "\n\n"
        "- [[index-cost]] (2) — spend and budgets\n"
        "- [[index-hermes]] (1) — the Hermes harness\n"
        "- [[index-ops]] (1) — operations and nightly logs\n"
        "- [[index-people]] (1) — pages about people\n"
        "- [[index-untagged]] (1) — pages with no tag\n"
    )
    assert out["indexes/index-cost.md"] == (
        "# cost\n" + BANNER + "\n\n"
        "## project\n- [[alpha]] — (no summary yet)\n\n"
        "## decision\n- [[beta]] — (no summary yet)\n"
    )
    assert "indexes/index-nodesc.md" not in out  # no pages: no file and no line
    assert "nodesc" not in out["index.md"]


def test_tags_sort_by_count_before_name(tmp_path):
    root = make(tmp_path, extra_pages={f"o{i}": "---\ntype: topic\ntags: [ops]\n---\nx\n" for i in range(2)})
    lines = [l for l in built(root)["index.md"].splitlines() if l.startswith("- ")]
    assert [l.split("]]")[0] for l in lines[:2]] == ["- [[index-ops", "- [[index-cost"]


def test_tag_without_description_has_no_dash(tmp_path):
    root = make(tmp_path, extra_tags={"nodesc": ""},
                extra_pages={"eps": "---\ntype: topic\ntags: [nodesc]\n---\nx\n"})
    assert "- [[index-nodesc]] (1)\n" in built(root)["index.md"]


def test_page_with_two_tags_is_in_both(tmp_path):
    out = built(make(tmp_path))
    assert "[[alpha]]" in out["indexes/index-hermes.md"]
    assert "[[alpha]]" in out["indexes/index-cost.md"]


def test_every_page_is_listed(tmp_path):
    fm = lambda body: f"---\n{body}\n---\nx\n"
    root = make(tmp_path, extra_pages={
        "p-notags": fm("type: topic\ntags: []"),
        "p-unknown": fm("type: topic\ntags: [nosuchtag]"),
        "p-badtype": fm("type: weird\ntags: [cost]"),
        "p-dup": fm("type: topic\ntags: [cost, cost]"),
        "p-badtags": fm("type: topic\ntags: {a: b}"),
    })
    out = built(root)
    subs = {k: v for k, v in out.items() if k.startswith("indexes/")}
    for name in ("delta", "p-notags", "p-unknown", "p-badtype", "p-dup", "p-badtags"):
        assert any(f"[[{name}]]" in v for v in subs.values()), name
    assert out["indexes/index-cost.md"].count("[[p-dup]]") == 1
    assert "## unsorted\n- [[p-badtype]]" in out["indexes/index-cost.md"]
    assert "[[p-unknown]]" in out["indexes/index-untagged.md"]


def test_untagged_is_last_even_when_largest(tmp_path):
    root = make(tmp_path, extra_pages={f"u{i}": "no frontmatter\n" for i in range(5)})
    lines = [l for l in built(root)["index.md"].splitlines() if l.startswith("- ")]
    assert lines[-1].startswith("- [[index-untagged]] (6)")


def test_summary_text(tmp_path):
    root = make(tmp_path, extra_pages={
        "s1": "---\ntype: topic\ntags: [cost]\nsummary: see [[gamma]] and [[beta|b]] and [[a#s]] [[a#s|c]]\n---\nx\n",
        "s2": '---\ntype: topic\ntags: [cost]\nsummary: ""\n---\nx\n',
        "s3": "---\ntype: topic\ntags: [cost]\nsummary: [a, b]\n---\nx\n",
    })
    page = built(root)["indexes/index-cost.md"]
    assert "- [[s1]] — see gamma and b and a c\n" in page
    assert "- [[s2]] — (no summary yet)\n" in page
    assert "- [[s3]] — (no summary yet)\n" in page


def test_plain():
    assert indexes.plain("[[a]] [[a|b]] [[a#s]] [[a#s|b]] x") == "a b a b x"


def test_build_ignores_infra_and_empty():
    front = "# Hermes Wiki — Index\n" + BANNER + "\n"
    assert indexes.build([], {}) == {"index.md": front + "\n"}
    assert indexes.build([], {"cost": "x"}) == {"index.md": front + "\n"}
    meta = {"type": "topic", "tags": ["cost"]}
    infra = Page("indexes/index-cost", Path("indexes/index-cost.md"), meta, "x\n", 1, True)
    page = Page("ordinary", Path("ordinary.md"), meta, "x\n", 1, False)
    out = indexes.build([infra, page], {"cost": "x"})
    assert out["index.md"] == front + "\n- [[index-cost]] (1) — x\n"
    assert set(out) == {"index.md", "indexes/index-cost.md"}
    assert "[[indexes/index-cost]]" not in out["indexes/index-cost.md"]
    assert "[[ordinary]]" in out["indexes/index-cost.md"]


def test_enabled(tmp_path):
    root = make(tmp_path)
    assert not indexes.enabled(root)
    indexes.generate(root)
    assert indexes.enabled(root)


def test_generate_is_idempotent(tmp_path):
    root = make(tmp_path)
    assert indexes.generate(root) > 0
    first = snapshot(root)
    assert indexes.generate(root) == 0
    assert snapshot(root) == first
    assert (root / "index.md").read_text(encoding="utf-8").startswith("# Hermes Wiki — Index\n")
    assert not any(p.name.startswith(".") and p.suffix == ".tmp" for p in root.rglob("*"))
    assert (root / "index.md").stat().st_mode & 0o044  # readable by others, unlike mkstemp's 0600


def test_generate_removes_only_stale_indexes(tmp_path):
    root = make(tmp_path)
    indexes.generate(root)
    (root / "indexes" / "index-old.md").write_text("old\n", encoding="utf-8")
    (root / "indexes" / "foo.md").write_text("mine\n", encoding="utf-8")
    assert indexes.generate(root) > 0
    assert indexes.generate(root) == 0
    assert "[[indexes/foo]]" in (root / "indexes" / "index-untagged.md").read_text(encoding="utf-8")
    assert not (root / "indexes" / "index-old.md").exists()
    assert (root / "indexes" / "foo.md").read_text(encoding="utf-8") == "mine\n"
    assert "indexes/foo" in {p.name for p in iter_pages(root) if not p.infra}


def _no_tags(root):
    (root / "TAGS.md").unlink()


def _empty_tags(root):
    (root / "TAGS.md").write_text("", encoding="utf-8")


def _no_pages(root):
    for p in iter_pages(root):
        if not p.infra:
            p.path.unlink()


def _symlinked_indexes(root):
    target = root.parent / "elsewhere"
    target.mkdir()
    (target / "keep.md").write_text("keep\n", encoding="utf-8")
    (root / "indexes").rename(root.parent / "moved")
    (root / "indexes").symlink_to(target)


@pytest.mark.parametrize("break_it", [_no_tags, _empty_tags, _no_pages, _symlinked_indexes])
def test_generate_fails_without_writing(tmp_path, break_it):
    root = make(tmp_path)
    indexes.generate(root)
    (root / "indexes" / "index-old.md").write_text("stale\n", encoding="utf-8")
    break_it(root)
    before = snapshot(root.parent)
    with pytest.raises(indexes.IndexesError):
        indexes.generate(root)
    assert snapshot(root.parent) == before


def test_generate_leaves_no_temp_file_on_write_error(tmp_path):
    root = make(tmp_path)
    before = snapshot(root)

    def boom(src, dst):
        raise OSError("disk full")

    with pytest.raises(indexes.IndexesError, match="disk full"):
        indexes.generate(root, replace=boom)
    assert set(snapshot(root)) == set(before)


def test_cli_indexes(tmp_path, capsys):
    root = make(tmp_path)
    assert cli.main(["indexes", "--root", str(root)]) == 0
    assert (root / "indexes" / "index-cost.md").is_file()
    (root / "TAGS.md").unlink()
    assert cli.main(["indexes", "--root", str(root)]) == 1
    assert capsys.readouterr().err.startswith("hermes-wiki: indexes: ")


# --- migrate -----------------------------------------------------------------------------------

FM = "---\ntype: topic\ntags: [cost]\n---\n"


def set_index(root, entries):
    """index.md with one `- [[name]] — text` line per item; a str item is a raw line."""
    lines = [e if isinstance(e, str) else f"- [[{e[0]}]] — {e[1]}" for e in entries]
    (root / "index.md").write_text("# Index\n\n" + "\n".join(lines) + "\n", encoding="utf-8")


def names(root):
    return [p.name for p in iter_pages(root) if not p.infra]


def default_index(root, replace=None, drop=(), extra=()):
    replace = replace or {}
    set_index(root, [(n, replace.get(n, f"{n} page")) for n in names(root) if n not in drop] + list(extra))


def migrate_root(tmp_path, pages=None, **kw):
    """A wiki whose `delta` has frontmatter, with an index.md entry for every page."""
    root = make(tmp_path, extra_pages={"delta": FM + "Delta body.\n", **(pages or {})}, **kw)
    default_index(root)
    return root


def without_summary(text):
    lines = text.splitlines(keepends=True)
    keep = [l for l in lines if not l.startswith("summary: ")]
    assert len(lines) - len(keep) == 1
    return "".join(keep)


def test_migrate_moves_summaries(tmp_path):
    crlf = "---\r\ntype: topic\r\ntags: [cost]\r\n---\r\nBody\r\nline\r\n"
    rule = "---\ntype: topic\ntags: [cost]\n---\nbody\n---\nnot frontmatter\n---\n"
    bare = "---\ntype: topic\ntags: [cost]\n---"  # no body, no final newline
    root = migrate_root(tmp_path, pages={"crlf": crlf, "rule": rule, "bare": bare})
    default_index(root, replace={
        "alpha": 'say "hi": a # b, see [[beta]] and [[beta|b]]',
        "beta": "with an alias",
        "gamma": "an en dash",
        "crlf": "windows",
        "rule": "has a rule in its body",
        "bare": "ends at the dash line",
    })
    lines = (root / "index.md").read_text(encoding="utf-8").splitlines()
    lines = [l.replace("[[beta]] — with", "[[beta|b]] - with").replace("[[gamma]] —", "[[gamma]] –") for l in lines]
    lines.insert(1, "Hand-written intro, not an entry.")
    lines.insert(4, "## A heading")  # directly after an entry
    (root / "index.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (root / "alpha.md").chmod(0o640)
    before = {n: (root / f"{n}.md").read_bytes() for n in names(root)}
    private = {n: schema.is_private(p.meta, schema.load_tags(root)) for p in iter_pages(root) for n in [p.name]}

    report = indexes.migrate(root)

    assert report == ["migrated 8 pages"]
    pages = {p.name: p for p in iter_pages(root)}
    assert pages["alpha"].meta["summary"] == 'say "hi": a # b, see beta and b'
    assert pages["beta"].meta["summary"] == "with an alias"
    assert pages["gamma"].meta["summary"] == "an en dash"
    assert pages["bare"].meta["summary"] == "ends at the dash line"
    for n, old in before.items():
        new = (root / f"{n}.md").read_bytes()
        assert without_summary(new.decode("utf-8")).encode("utf-8") == old, n
        assert schema.is_private(pages[n].meta, schema.load_tags(root)) == private[n], n
    assert 'summary: "say \\"hi\\": a # b, see beta and b"\n---\n' in (root / "alpha.md").read_text(encoding="utf-8")
    assert (root / "alpha.md").stat().st_mode & 0o777 == 0o640
    assert (root / "crlf.md").read_bytes().count(b"\r\n") == 7
    assert indexes.enabled(root)
    assert "[[alpha]] — say \"hi\": a # b, see beta and b\n" in (root / "indexes" / "index-hermes.md").read_text(encoding="utf-8")
    with pytest.raises(indexes.IndexesError, match="already has generated subindexes"):
        indexes.migrate(root)


def _no_entry(root):
    default_index(root, drop=("beta",))
    return "beta"


def _entry_without_page(root):
    default_index(root, extra=["- [[ghost]] — x"])
    return "ghost"


def _second_entry(root):
    default_index(root, extra=["- [[beta]] — again"])
    return "beta"


def _entry_without_text(root):
    default_index(root, replace={"beta": ""})
    return "beta"


def _entry_with_empty_link(root):
    default_index(root, replace={"beta": "[[]]"})
    return "beta"


def _other_list_line(root):
    default_index(root, extra=["- a note, not an entry"])
    return "a note, not an entry"


def _no_frontmatter(root):
    (root / "delta.md").write_text("Delta has none.\n", encoding="utf-8")
    return "delta"


def _bad_utf8(root):
    (root / "beta.md").write_bytes(b"---\ntype: topic\ntags: [cost]\n---\n\xff\n")
    return "beta"


def _closing_dash_too_far(root):
    (root / "beta.md").write_text("---\ntype: topic\ntags: [cost]\n" + "# c\n" * 36 + "---\nbody\n", encoding="utf-8")
    return "beta"


def _links_to_private(root):
    default_index(root, replace={"beta": "see [[gamma|someone]]"})
    return "beta"


def _links_to_private_by_basename(root):
    (root / "nights" / "p.md").write_text("---\ntype: person\ntags: [cost]\n---\nx\n", encoding="utf-8")
    default_index(root, replace={"beta": "see [[p]]"})
    return "beta: its summary links to the private page nights/p"


def _subindexes_exist(root):
    indexes.generate(root)
    return "subindexes"


def _tags_missing(root):
    (root / "TAGS.md").unlink()
    return "TAGS.md"


def _tags_empty(root):
    (root / "TAGS.md").write_text("", encoding="utf-8")
    return "TAGS.md"


def _index_symlink(root):
    (root / "index.md").rename(root.parent / "real-index.md")
    (root / "index.md").symlink_to(root.parent / "real-index.md")
    return "index.md is a symlink"


def _index_missing(root):
    (root / "index.md").unlink()
    return "index.md: cannot read it"


def _no_pages(root):
    for n in names(root):
        (root / f"{n}.md").unlink()
    set_index(root, [])
    return "the wiki has no pages"


def _indexes_symlink(root):
    (root.parent / "elsewhere").mkdir()
    (root / "indexes").symlink_to(root.parent / "elsewhere")
    return "indexes is a symlink"


def _separator(ch, label):
    def problem(root):
        default_index(root, replace={"beta": f"first half{ch}second half"})
        return "index.md line"
    problem.__name__ = f"_separator_{label}"
    return problem


def _continuation(text, label):
    def problem(root):
        default_index(root, extra=[text])
        return "index.md line"
    problem.__name__ = f"_continuation_{label}"
    return problem


def _raw_entry(text, label):
    def problem(root):
        default_index(root, drop=("beta",), extra=[text])
        return "not an entry"
    problem.__name__ = f"_malformed_{label}"
    return problem


def _dash_without_space(root):
    default_index(root, drop=("beta",), extra=["- [[beta]] —text"])
    return "not an entry"


def _blank_summary(root):
    (root / "beta.md").write_text('---\ntype: topic\ntags: [cost]\nsummary: ""\n---\nx\n', encoding="utf-8")
    return "beta"


def _list_summary(root):
    (root / "beta.md").write_text("---\ntype: topic\ntags: [cost]\nsummary: [a, b]\n---\nx\n", encoding="utf-8")
    return "beta"


def _link_to_nothing(root):
    default_index(root, replace={"beta": "see [[nowhere]]"})
    return "beta"


def _link_to_private_heading(root):
    default_index(root, replace={"beta": "see [[gamma#x]]"})
    return "beta"


def _indexes_is_a_file(root):
    (root / "indexes").write_text("not a directory\n", encoding="utf-8")
    return "indexes is not a directory"


def _tags_not_utf8(root):
    (root / "TAGS.md").write_bytes(b"- cost \xff\n")
    return "TAGS.md"


PROBLEMS = [_no_entry, _entry_without_page, _second_entry, _entry_without_text, _entry_with_empty_link,
            _other_list_line, _no_frontmatter, _bad_utf8, _closing_dash_too_far, _links_to_private,
            _links_to_private_by_basename, _subindexes_exist, _tags_missing, _tags_empty, _index_symlink,
            _index_missing, _indexes_symlink, _no_pages,
            _separator("\u2028", "line_separator"), _separator("\u2029", "paragraph_separator"),
            _separator("\x0c", "form_feed"), _separator("\x0b", "vertical_tab"), _separator("\x85", "next_line"),
            _separator("\r", "lone_cr"),
            _continuation("  second half", "indented"), _continuation("continued", "plain"),
            _continuation("  - more detail", "indented_bullet"),
            _raw_entry("- [[beta]] -- text", "double_dash"), _raw_entry("- [[beta]]-like thing — real", "glued_dash"),
            _raw_entry("- [[beta]] text without a dash", "no_dash"), _dash_without_space,
            _blank_summary, _list_summary, _link_to_nothing, _link_to_private_heading,
            _indexes_is_a_file, _tags_not_utf8]


@pytest.mark.parametrize("problem", PROBLEMS)
def test_migrate_aborts_and_writes_nothing(tmp_path, problem):
    root = migrate_root(tmp_path)
    named = problem(root)
    before = snapshot(root.parent)
    with pytest.raises(indexes.IndexesError) as e:
        indexes.migrate(root)
    assert named in str(e.value)
    assert "migrated" not in str(e.value)  # nothing was written, so no message may say otherwise
    assert snapshot(root.parent) == before


def test_migrate_reports_every_problem(tmp_path):
    root = migrate_root(tmp_path)
    default_index(root, drop=("beta",), extra=["- [[ghost]] — x"])
    (root / "delta.md").write_text("none\n", encoding="utf-8")
    with pytest.raises(indexes.IndexesError) as e:
        indexes.migrate(root)
    lines = str(e.value).splitlines()
    assert len(lines) == 3
    assert [n for n in ("beta", "ghost", "delta") if any(n in l for l in lines)] == ["beta", "ghost", "delta"]


def test_migrate_leaves_existing_and_generated_pages(tmp_path):
    own = '---\ntype: topic\ntags: [cost]\nsummary: "newer, mine"\n---\nx\n'
    generated = "---\ntype: log\ntags: [cost]\n---\nrendered\n"
    done = '---\ntype: log\ntags: [cost]\nsummary: "rendered"\n---\nrendered\n'
    root = migrate_root(tmp_path, pages={
        "own": own, "repos": generated, "pr-digest": generated, "agent-todos": done})
    default_index(root, drop=("own", "repos", "agent-todos"), extra=["- [[agent-todos]] — old text"])
    before = {n: (root / f"{n}.md").read_bytes() for n in ("own", "repos", "pr-digest", "agent-todos")}
    assert indexes.migrate(root) == ["skipped pr-digest: its renderer writes the summary",
                                     "skipped repos: its renderer writes the summary", "migrated 5 pages"]
    assert {n: (root / f"{n}.md").read_bytes() for n in before} == before


def test_migrate_can_be_rerun_after_a_write_fails(tmp_path):
    root = migrate_root(tmp_path)
    clean = migrate_root(tmp_path / "clean")
    indexes.migrate(clean)
    calls = []

    def flaky(src, dst):
        calls.append(dst)
        if len(calls) == 3:
            raise OSError("disk full")
        os.replace(src, dst)

    with pytest.raises(indexes.IndexesError, match="disk full") as e:
        indexes.migrate(root, replace=flaky)
    assert "partly migrated" in str(e.value) and "run it again" in str(e.value)
    assert not indexes.enabled(root)
    assert not any(p.name.endswith(".tmp") for p in root.rglob("*"))
    assert indexes.migrate(root) == ["migrated 3 pages"]
    assert {n: (root / f"{n}.md").read_bytes() for n in names(root)} == \
        {n: (clean / f"{n}.md").read_bytes() for n in names(clean)}


def test_cli_indexes_migrate(tmp_path, capsys):
    root = migrate_root(tmp_path)
    assert cli.main(["indexes", "--root", str(root), "--migrate"]) == 0
    assert capsys.readouterr().out == "migrated 5 pages\n"
    assert cli.main(["indexes", "--root", str(root), "--migrate"]) == 1
    assert "already has generated subindexes" in capsys.readouterr().err
    before = snapshot(root)
    assert cli.main(["indexes", "--root", str(root)]) == 0
    assert snapshot(root) == before


def test_migrate_names_an_entry_with_no_text(tmp_path):
    root = migrate_root(tmp_path)
    default_index(root, drop=("beta",), extra=["- [[beta]] —"])
    with pytest.raises(indexes.IndexesError, match="the entry for beta has no text"):
        indexes.migrate(root)


def test_migrate_uses_the_closing_dash_line_ending(tmp_path):
    mixed = "---\ntype: topic\r\ntags: [cost]\r\n---\nbody\r\n"
    unix_then_crlf = "---\ntype: topic\ntags: [cost]\n---\r\nbody\n"
    no_final_newline = "---\r\ntype: topic\r\ntags: [cost]\r\n---"
    root = migrate_root(tmp_path, pages={"mixed": mixed, "ulf": unix_then_crlf, "nofinal": no_final_newline})
    indexes.migrate(root)
    assert (root / "mixed.md").read_bytes().decode().startswith(
        '---\ntype: topic\r\ntags: [cost]\r\nsummary: "mixed page"\n---\nbody\r\n')
    assert (root / "ulf.md").read_bytes().decode().startswith(
        '---\ntype: topic\ntags: [cost]\nsummary: "ulf page"\r\n---\r\nbody\n')
    assert (root / "nofinal.md").read_bytes().decode() == (
        '---\r\ntype: topic\r\ntags: [cost]\r\nsummary: "nofinal page"\r\n---')
    for n in ("mixed", "ulf", "nofinal"):
        assert {p.name: p for p in iter_pages(root)}[n].meta["summary"] == f"{n} page"


def test_migrate_accepts_the_closing_dashes_on_line_39(tmp_path):
    page = "---\ntype: topic\ntags: [cost]\n" + "# c\n" * 35 + "---\nbody\n"
    assert page.splitlines().index("---", 1) == 38  # line 39
    root = migrate_root(tmp_path, pages={"long": page})
    indexes.migrate(root)
    meta = {p.name: p for p in iter_pages(root)}["long"].meta
    assert meta["summary"] == "long page"


def test_migrate_follows_its_advice_when_generate_fails(tmp_path):
    root = migrate_root(tmp_path)
    clean = migrate_root(tmp_path / "clean")
    indexes.migrate(clean)

    def fail_on_subindexes(src, dst):
        if Path(dst).parent.name == "indexes":
            raise OSError("disk full")
        os.replace(src, dst)

    with pytest.raises(indexes.IndexesError, match="disk full") as e:
        indexes.migrate(root, replace=fail_on_subindexes)
    assert "the pages are migrated" in str(e.value) and "hermes-wiki indexes --root" in str(e.value)
    assert cli.main(["indexes", "--root", str(root)]) == 0
    assert snapshot(root) == snapshot(clean)
