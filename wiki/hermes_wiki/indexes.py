"""Generated wiki indexes: the front page `index.md` and one `indexes/index-<tag>.md` per tag."""
import os
import re
from pathlib import Path

from . import schema
from .pages import Page, iter_pages

TYPE_ORDER = ("project", "topic", "decision", "how-to", "org", "person", "commitment", "log")
UNTAGGED = "untagged"
UNTAGGED_DESCRIPTION = "pages with no tag"
NO_SUMMARY = "(no summary yet)"
BANNER = "<!-- Generated from page frontmatter. Edits are lost; change the page's summary or tags instead. -->"

_WIKILINK = re.compile(r"\[\[([^\]|#]*)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]")
_GENERATED = re.compile(r"index-[a-z0-9-]+\.md")


class IndexesError(Exception):
    pass


def plain(text: str) -> str:
    """Wikilinks as plain text: `[[a]]` and `[[a#s]]` become `a`, `[[a|b]]` and `[[a#s|b]]` become `b`."""
    return _WIKILINK.sub(lambda m: m.group(2) if m.group(2) is not None else m.group(1), text)


def _summary(page: Page) -> str:
    value = (page.meta or {}).get("summary")
    if not isinstance(value, str):
        return NO_SUMMARY
    return " ".join(plain(value).split()) or NO_SUMMARY


def _page_tags(page: Page, tags: dict[str, str]) -> list[str]:
    listed = schema.tag_list((page.meta or {}).get("tags")) or []
    found = [t for t in dict.fromkeys(listed) if t in tags and t != UNTAGGED]
    return found or [UNTAGGED]


def _type(page: Page) -> str:
    value = (page.meta or {}).get("type")
    typ = schema.normal_tag(value) if isinstance(value, str) else ""
    return typ if typ in TYPE_ORDER else "unsorted"


def _subindex(tag: str, pages: list[Page]) -> str:
    lines = [f"# {tag}", BANNER]
    for typ in (*TYPE_ORDER, "unsorted"):
        group = sorted((p for p in pages if _type(p) == typ), key=lambda p: p.name)
        if group:
            lines += ["", f"## {typ}"] + [f"- [[{p.name}]] — {_summary(p)}" for p in group]
    return "\n".join(lines) + "\n"


def build(pages: list[Page], tags: dict[str, str]) -> dict[str, str]:
    """File path (relative to the wiki root) to content. Pure: no reading, no clock."""
    by_tag: dict[str, list[Page]] = {}
    for page in pages:
        if page.infra:
            continue
        for tag in _page_tags(page, tags):
            by_tag.setdefault(tag, []).append(page)
    descriptions = {**tags, UNTAGGED: UNTAGGED_DESCRIPTION}
    ordered = sorted((t for t in by_tag if t != UNTAGGED), key=lambda t: (-len(by_tag[t]), t))
    if UNTAGGED in by_tag:
        ordered.append(UNTAGGED)
    front = ["# Hermes Wiki — Index", BANNER, ""]
    out: dict[str, str] = {}
    for tag in ordered:
        desc = descriptions[tag]
        front.append(f"- [[index-{tag}]] ({len(by_tag[tag])})" + (f" — {desc}" if desc else ""))
        out[f"indexes/index-{tag}.md"] = _subindex(tag, by_tag[tag])
    return {"index.md": "\n".join(front) + "\n", **out}


def _existing(root: Path) -> list[str]:
    folder = root / "indexes"
    if not folder.is_dir():
        return []
    return sorted(f"indexes/{p.name}" for p in folder.iterdir() if _GENERATED.fullmatch(p.name) and p.is_file())


def enabled(root: Path) -> bool:
    """True once the wiki has opted in by having at least one generated subindex."""
    return bool(_existing(Path(root)))


def generate(root: Path, *, replace=os.replace) -> int:
    """Write the generated files under root and delete stale subindexes; returns files written or deleted."""
    root = Path(root)
    for rel in ("indexes", "index.md"):
        if (root / rel).is_symlink():
            raise IndexesError(f"{rel} is a symlink")
    tags = schema.tag_descriptions(root)
    if not tags:
        raise IndexesError("TAGS.md is missing, empty or has no tags")
    pages = iter_pages(root)
    if not any(not p.infra for p in pages):
        raise IndexesError("the wiki has no pages")
    wanted = build(pages, tags)
    changed = 0
    try:
        for rel, text in wanted.items():
            path = root / rel
            data = text.encode("utf-8")
            if path.is_file() and path.read_bytes() == data:
                continue
            path.parent.mkdir(exist_ok=True)
            tmp = path.with_name(f".{path.name}.tmp")  # not *.md, so no page scan sees it
            try:
                tmp.write_bytes(data)
                replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
            changed += 1
        for rel in _existing(root):
            if rel not in wanted:
                (root / rel).unlink()
                changed += 1
    except OSError as e:
        raise IndexesError(str(e)) from e
    return changed
