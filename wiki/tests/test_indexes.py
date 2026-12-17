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
