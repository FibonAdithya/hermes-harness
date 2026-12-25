"""Turn snapshots into posts, baselines and audience differences. No file access."""
import re
from dataclasses import dataclass
from datetime import date, datetime
from statistics import median

from .linkedin_export import posted_at

SETTLED_DAYS = 7
BASELINE_MAX, BASELINE_MIN = 10, 5
GAPS_SHOWN = 5
METRICS = ("impressions", "engagements_per_1k", "comments_per_1k", "followers_gained")
_ENGAGEMENTS = ("reactions", "comments", "reposts", "saves", "sends")
_AUDIENCE = ("Seniority", "Job title", "Industry")

_SLUG = re.compile(r"/posts/[^/_]*_(.+)-(?:share|activity|ugcPost)-\d")
_PERCENT = re.compile(r"(\d+)%", re.ASCII)


@dataclass(frozen=True)
class Post:
    id: str
    url: str
    label: str
    kind: str  # "original", "repost", or "unknown" for a post seen only in TOP POSTS
    published: date
    posted: datetime | None
    figures: dict
    age: int  # days from publishing to the end of the export the figures come from
    state: str  # "settled", "growing", "left" or "range_only"


@dataclass(frozen=True)
class Usual:
    n: int
    medians: dict[str, float | None] | None


def _end(snapshot: dict) -> date:
    return date.fromisoformat(snapshot["end"])


def _days(snapshot: dict) -> int:
    return (_end(snapshot) - date.fromisoformat(snapshot["start"])).days + 1


def _oldest(snapshots: list[dict]) -> dict:
    """The smallest end; the shorter range, then the hash, decide a tie, so list order never does."""
    return min(snapshots, key=lambda s: (_end(s), _days(s), s["sha256"]))


def _newest(snapshots: list[dict]) -> dict:
    return min(snapshots, key=lambda s: (-_end(s).toordinal(), _days(s), s["sha256"]))


def latest(snapshots: list[dict]) -> dict | None:
    return _newest(snapshots) if snapshots else None


def previous(snapshots: list[dict], current: dict) -> dict | None:
    """The newest export of the same length that shares no day with `current`."""
    return latest([s for s in snapshots if _days(s) == _days(current) and s["end"] < current["start"]])


def _label(url: str, pid: str) -> str:
    m = _SLUG.search(url)
    return m.group(1).replace("-", " ") if m else pid


def _find(snapshot: dict, section: str, pid: str) -> dict | None:
    return next((p for p in snapshot[section] if p["id"] == pid), None)


def _build(pid: str, snapshots: list[dict], newest_end: date) -> Post:
    held = [s for s in snapshots if _find(s, "posts", pid)]
    if held:
        published = date.fromisoformat(_find(_newest(held), "posts", pid)["published"])
        old_enough = [s for s in held if (_end(s) - published).days >= SETTLED_DAYS]
        used = _oldest(old_enough) if old_enough else _newest(held)
        entry = _find(used, "posts", pid)
        figures = entry
        kind = "repost" if entry["type"] == "Repost" else "original"
        state = "settled" if old_enough else "growing" if _end(used) == newest_end else "left"
    else:
        used = _newest([s for s in snapshots if _find(s, "top", pid)])
        entry = _find(used, "top", pid)
        published = date.fromisoformat(entry["published"])
        figures, kind, state = {"impressions": entry["impressions"]}, "unknown", "range_only"
    return Post(id=pid, url=entry["url"], label=_label(entry["url"], pid), kind=kind, published=published,
                posted=posted_at(pid, published), figures=figures, age=(_end(used) - published).days, state=state)


def build_posts(snapshots: list[dict]) -> list[Post]:
    """Every post in any snapshot, once, newest first."""
    ids = {p["id"] for s in snapshots for section in ("posts", "top") for p in s[section]}
    if not ids:
        return []
    newest_end = _end(_newest(snapshots))
    return [_build(pid, snapshots, newest_end) for pid in sorted(ids, key=int, reverse=True)]


def metrics(figures: dict) -> dict[str, float | None]:
    impressions = figures.get("impressions")
    parts = [figures.get(k) for k in _ENGAGEMENTS]

    def rate(count: int | None) -> float | None:
        return None if count is None or not impressions else count * 1000 / impressions

    return {"impressions": impressions,
            "engagements_per_1k": rate(None if None in parts else sum(parts)),
            "comments_per_1k": rate(figures.get("comments")),
            "followers_gained": figures.get("followers_gained")}


def usual(post: Post, posts: list[Post]) -> Usual:
    """Medians of the settled posts of the same kind before this one."""
    before = sorted((p for p in posts if p.state == "settled" and p.kind == post.kind and int(p.id) < int(post.id)),
                    key=lambda p: int(p.id), reverse=True)[:BASELINE_MAX]
    if len(before) < BASELINE_MIN:
        return Usual(len(before), None)
    rows = [metrics(p.figures) for p in before]
    medians = {}
    for name in METRICS:
        known = [r[name] for r in rows if r[name] is not None]
        medians[name] = median(known) if len(known) >= BASELINE_MIN else None
    return Usual(len(before), medians)


def audience_gaps(snapshot: dict) -> tuple[list[tuple[str, str, int, int]], list[tuple[str, str, int]]]:
    """Largest viewer/follower differences, and the largest viewer groups the follower list lacks.

    `< 1%` is never used in arithmetic, so a group with it on either side is in neither list.
    """
    followers = {(c, v): pct for c, v, pct in snapshot["followers_demo"]}
    both, only = [], []
    for category, value, pct in snapshot["viewers_demo"]:
        seen = _PERCENT.fullmatch(pct)
        if category not in _AUDIENCE or not seen:
            continue
        if (category, value) not in followers:
            only.append((category, value, int(seen.group(1))))
        elif (theirs := _PERCENT.fullmatch(followers[category, value])):
            both.append((category, value, int(seen.group(1)), int(theirs.group(1))))
    both.sort(key=lambda g: (-abs(g[2] - g[3]), g[0], g[1]))
    only.sort(key=lambda g: (-g[2], g[0], g[1]))
    return both[:GAPS_SHOWN], only[:GAPS_SHOWN]
