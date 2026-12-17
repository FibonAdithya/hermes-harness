"""Generated wiki indexes: the front page `index.md` and one `indexes/index-<tag>.md` per tag."""
import os
import re
import shutil
from pathlib import Path

from . import frontmatter, schema
from .pages import Page, iter_pages, links, resolve

TYPE_ORDER = ("project", "topic", "decision", "how-to", "org", "person", "commitment", "log")
UNTAGGED = "untagged"
UNTAGGED_DESCRIPTION = "pages with no tag"
NO_SUMMARY = "(no summary yet)"
BANNER = "<!-- Generated from page frontmatter. Edits are lost; change the page's summary or tags instead. -->"

_WIKILINK = re.compile(r"\[\[([^\]|#]*)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]")
_GENERATED = re.compile(r"index-[a-z0-9-]+\.md")
_ENTRY = re.compile(r"- \[\[([^\]|]*)(?:\|[^\]]*)?\]\] +[—–-](?: +(.*))?")
# Scripts rewrite these pages, so a summary added by hand is lost: their renderers write it.
# `pr-digest` is rendered by the research-assistant repo.
GENERATED_PAGES = ("agent-todos", "pr-digest", "repos", "repos-private")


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


def _ending(line: str) -> str:
    if line.endswith("\r\n"):
        return "\r\n"
    return line[-1] if line[-1:] in ("\n", "\r") else ""


def _insert_summary(text: str, summary: str) -> str | None:
    """text with a `summary` line before the closing `---`, or None when it has no closing `---` the parser sees.

    The new line ends like the closing `---` line, or like the line before it when `---` ends the file."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        return None
    for i in range(1, min(len(lines), frontmatter._MAX_LINES)):
        if lines[i].rstrip("\r\n") == "---":
            eol = _ending(lines[i]) or _ending(lines[i - 1])
            if not eol:
                return None
            line = f"summary: {frontmatter._quote(summary)}{eol}"
            return "".join(lines[:i]) + line + "".join(lines[i:])
    return None


def _read(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as f:  # strict: bad UTF-8 raises
        return f.read()


def _entries(root: Path, pages: list[Page], problems: list[str]) -> dict[str, str]:
    """Page name to the raw summary text of its entry in index.md."""
    path = root / "index.md"
    if path.is_symlink():
        problems.append("index.md is a symlink")
        return {}
    try:
        text = _read(path)
    except (OSError, UnicodeDecodeError) as e:
        problems.append(f"index.md: cannot read it: {e}")
        return {}
    found: dict[str, str] = {}
    after_entry = False
    for n, line in enumerate(text.split("\n"), 1):
        line = line.removesuffix("\r")
        if len(line.splitlines()) > 1:  # a form feed, U+2028 or lone CR would end the line early elsewhere
            problems.append(f"index.md line {n}: contains a line separator other than a newline")
            after_entry = False
            continue
        if not line.startswith("- "):
            if after_entry and line.strip() and not line.startswith("#"):
                problems.append(f"index.md line {n}: continues the entry above: {line.strip()}")
            after_entry = False
            continue
        after_entry = True
        m = _ENTRY.fullmatch(line)
        if m is None:
            problems.append(f"index.md line {n}: not an entry: {line}")
            continue
        name, raw = m.group(1).strip(), (m.group(2) or "").strip()
        page = resolve(name, pages)
        if page is None:
            problems.append(f"index.md line {n}: no page [[{name}]]")
        elif page.name in found:
            problems.append(f"index.md line {n}: a second entry for {page.name}")
        elif not " ".join(plain(raw).split()):
            problems.append(f"index.md line {n}: the entry for {page.name} has no text")
        else:
            found[page.name] = raw
    return found


def _migrated(page: Page, raw: str, pages: list[Page], tags: set[str]) -> tuple[str | None, list[str]]:
    """The page's new text, or None with the problems that stop it."""
    try:
        text = _read(page.path)
    except (OSError, UnicodeDecodeError) as e:
        return None, [f"{page.name}: cannot read it: {e}"]
    meta, body = frontmatter.parse(text)
    if meta is None:
        return None, [f"{page.name}: no frontmatter"]
    private = schema.is_private(meta, tags)
    if not private:
        for target in links(raw):
            hit = resolve(target, pages)
            if hit is None:
                return None, [f"{page.name}: its summary links to [[{target}]], which is no page"]
            if not hit.infra and schema.is_private(hit.meta, tags):
                return None, [f"{page.name}: its summary links to the private page {hit.name}"]
    summary = " ".join(plain(raw).split())
    new = _insert_summary(text, summary)
    if new is None:
        return None, [f"{page.name}: cannot place the summary line"]
    meta2, body2 = frontmatter.parse(new)
    if meta2 != {**meta, "summary": summary} or body2 != body or schema.is_private(meta2, tags) != private:
        return None, [f"{page.name}: adding the summary changes how the page reads"]
    return new, []


def migrate(root: Path, *, replace=os.replace) -> list[str]:
    """Move each page's summary from the hand-written index.md into the page's frontmatter, then generate.

    Collects every problem before writing anything. Pages that already have a summary are left alone,
    so after an interrupted run, running it again finishes the job."""
    root = Path(root)
    problems: list[str] = []
    if enabled(root):
        problems.append("the wiki already has generated subindexes")
    folder = root / "indexes"
    if folder.is_symlink():
        problems.append("indexes is a symlink")
    elif folder.exists() and not folder.is_dir():
        problems.append("indexes is not a directory")
    try:
        tags = schema.tag_descriptions(root)
    except UnicodeDecodeError:
        tags = {}
        problems.append("TAGS.md is not valid UTF-8")
    if not tags and not any("TAGS.md" in p for p in problems):
        problems.append("TAGS.md is missing, empty, a symlink or has no tags")
    pages = iter_pages(root)
    content = [p for p in pages if not p.infra]
    if not content:
        problems.append("the wiki has no pages")
    entries = _entries(root, pages, problems)
    report: list[str] = []
    todo: list[tuple[Page, str]] = []
    for page in content:
        has_summary = page.meta is not None and "summary" in page.meta
        if page.name in GENERATED_PAGES:
            if not has_summary:
                report.append(f"skipped {page.name}: its renderer writes the summary")
            continue
        if has_summary:
            if not (isinstance(page.meta["summary"], str) and " ".join(plain(page.meta["summary"]).split())):
                problems.append(f"{page.name}: its summary is blank or not text")
            continue
        if page.name not in entries:
            problems.append(f"{page.name}: no entry in index.md and no summary")
            continue
        new, found = _migrated(page, entries[page.name], pages, set(tags))
        problems += found
        if new is not None:
            todo.append((page, new))
    if problems:
        raise IndexesError("\n".join(problems))
    try:
        for page, new in todo:
            tmp = page.path.with_name(f".{page.path.name}.tmp")  # not *.md, so no page scan sees it
            try:
                with open(tmp, "w", encoding="utf-8", newline="") as f:
                    f.write(new)
                shutil.copymode(page.path, tmp)
                replace(tmp, page.path)
            finally:
                tmp.unlink(missing_ok=True)
    except OSError as e:
        raise IndexesError(f"{e}\nthe wiki may be partly migrated; run it again: pages that already have a summary are left alone") from e
    try:
        generate(root, replace=replace)
    except IndexesError as e:
        raise IndexesError(f"{e}\nthe pages are migrated; run `hermes-wiki indexes --root {root}` to finish") from e
    return report + [f"migrated {len(todo)} pages"]
