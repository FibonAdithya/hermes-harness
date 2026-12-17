"""Filtered public export of a wiki checkout: no private pages, no dangling private links."""
import os
import re
import shutil
from dataclasses import replace
from pathlib import Path

from .indexes import build
from .pages import iter_pages, links, resolve
from .schema import INFRA_PAGES, is_private, load_tags, tag_descriptions

_LINK = re.compile(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]")
_HEAD_FILE = ".source-head"
# Written next to the head: bump it whenever the privacy filter changes, so an export made by
# the old filter is rebuilt even when the wiki's HEAD has not moved. Bump it as well when the
# generated index output changes.
FILTER_VERSION = "filter-v5"


def _strip_links(text: str, visible) -> str:
    def repl(m):
        target = m.group(1).strip()
        return m.group(0) if visible(target) else target

    return _LINK.sub(repl, text)


def _links_hidden(text, visible) -> bool:
    return isinstance(text, str) and not all(visible(t) for t in links(text))


def _without_hidden_summary(page, visible):
    """The page, with its summary dropped when that summary links to a page the export hides:
    the index would print the link's target or alias as text."""
    meta = page.meta
    if isinstance(meta, dict) and _links_hidden(meta.get("summary"), visible):
        return replace(page, meta={k: v for k, v in meta.items() if k != "summary"})
    return page


def _plain_file(src: Path, name: str) -> Path | None:
    """src/name when it is a regular file, not a symlink: git checks symlinks out, and one
    could point at a private page or any file on the host."""
    path = src / name
    if path.is_symlink() or not path.is_file():
        return None
    return path


def _unique_dir(parent: Path, base: str) -> Path:
    path = parent / base
    n = 0
    while path.exists() or path.is_symlink():
        n += 1
        path = parent / f"{base}-{n}"
    return path


def export_public(src: Path, dest: Path, head: str, now: float, keep_seconds: int = 86400) -> int:
    """Build a public copy of src and point the symlink dest at it.

    Returns the number of pages exported, or -1 when dest already holds `head`.
    """
    src, dest = Path(src), Path(dest)
    if dest.exists() and not dest.is_symlink():
        raise RuntimeError(f"{dest} is a real directory, not a symlink; refusing to replace it")
    try:
        if (dest / _HEAD_FILE).read_text(encoding="utf-8").strip() == f"{head} {FILTER_VERSION}":
            return -1
    except OSError:
        pass

    pages = iter_pages(src)
    # Tags must come from TAGS.md. A missing or empty TAGS.md gives an empty set, so every page
    # with a non-empty tag list stays private (fail closed).
    allowed = load_tags(src)
    exported = [p for p in pages if not p.infra and not is_private(p.meta, allowed_tags=allowed)]
    # The source's generated subindexes are not visible: the export builds its own from public pages.
    visible_pages = exported + [p for p in pages if p.name in INFRA_PAGES]

    def visible(target: str) -> bool:
        return resolve(target, visible_pages) is not None

    parent = dest.parent
    parent.mkdir(parents=True, exist_ok=True)
    new = _unique_dir(parent, f".{dest.name}.{int(now)}")
    new.mkdir()
    try:
        for p in exported:
            out = new / p.path.relative_to(src)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(_strip_links(p.path.read_text(encoding="utf-8", errors="replace"), visible),
                           encoding="utf-8")
        tags_md = _plain_file(src, "TAGS.md")
        if tags_md is not None:
            shutil.copyfile(tags_md, new / "TAGS.md")
        conventions = _plain_file(src, "CONVENTIONS.md")
        if conventions is not None:
            (new / "CONVENTIONS.md").write_text(
                _strip_links(conventions.read_text(encoding="utf-8", errors="replace"), visible),
                encoding="utf-8")
        descriptions = {t: "" if _links_hidden(d, visible) else d for t, d in tag_descriptions(src).items()}
        indexed = [_without_hidden_summary(p, visible) for p in exported]
        for rel, text in build(indexed, descriptions).items():
            out = new / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
        (new / _HEAD_FILE).write_text(f"{head} {FILTER_VERSION}\n", encoding="utf-8")

        if dest.is_symlink():
            # Retention counts from retirement, not creation: a container may have just mounted it.
            try:
                os.utime(dest.resolve(), (now, now))
            except OSError:
                pass
        tmp_link = parent / f".{dest.name}.swap"
        if tmp_link.is_symlink():
            tmp_link.unlink()
        os.symlink(new.name, tmp_link)
        os.replace(tmp_link, dest)
    except BaseException:
        shutil.rmtree(new, ignore_errors=True)
        raise

    # Old exports stay for keep_seconds: a running task container bind-mounts one.
    for old in parent.glob(f".{dest.name}.*"):
        if old == new or old.is_symlink() or not old.is_dir():
            continue
        if now - old.stat().st_mtime > keep_seconds:
            shutil.rmtree(old, ignore_errors=True)
    return len(exported)
