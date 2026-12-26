"""Render linkedin/performance.md. The droplet's linkedin-weekly.py reads the `Latest export:` line."""
from datetime import date

from . import frontmatter
from .linkedin_notes import parse_notes
from .linkedin_stats import (BASELINE_MIN, METRICS, Post, audience_gaps, build_posts, latest, metrics, previous,
                             usual)

SUMMARY = ("LinkedIn post results from the weekly analytics exports: figures per post, comparison with the usual "
           "post, audience")
PATTERNS_NEED = 10
_LABEL_MAX = 60
_NOT_SETTLED = {"growing": "still growing", "left": "left the export before 7 days",
                "range_only": "total for the export's dates only"}
_CELL = str.maketrans("|[]\n\r", "     ")


def _cell(text: str) -> str:
    return text.translate(_CELL)


def _figure(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value:.1f}" if isinstance(value, float) else str(value)


def _ratio(value: float | None, base: float | None) -> str | None:
    return None if value is None or not base else f"{value / base:.1f}x"


def _post_row(post: Post, posts: list[Post]) -> str:
    own = metrics(post.figures)
    figures = {name: _figure(own[name]) for name in METRICS}
    if post.state != "settled":
        versus = _NOT_SETTLED[post.state]
    else:
        base = usual(post, posts)
        if base.medians is None:
            versus = f"not enough posts for a baseline ({base.n} of {BASELINE_MIN})"
        else:
            ratios = {name: _ratio(own[name], base.medians[name]) for name in METRICS}
            versus = ratios.pop("impressions") or "-"
            for name, ratio in ratios.items():
                if ratio:
                    figures[name] += f" ({ratio})"
    posted = f"{post.posted:%Y-%m-%d %H:%M}" if post.posted else post.published.isoformat()
    link = f"[{_cell(post.label)[:_LABEL_MAX]}]({post.url.replace('|', '%7C')})"
    cells = [posted, link, post.kind, figures["impressions"], versus, figures["engagements_per_1k"],
             figures["comments_per_1k"], figures["followers_gained"], f"{post.age} days"]
    return "| " + " | ".join(cells) + " |"


def _this_week(snapshots: list[dict], current: dict) -> list[str]:
    before = previous(snapshots, current)

    def values(s: dict) -> list[int]:
        return [s["account"]["impressions"], s["account"]["members_reached"],
                sum(d["count"] for d in s["new_followers"])]

    span = f"{current['start']} to {current['end']}"
    names = ("Impressions", "Members reached", "New followers")
    if before is None:
        return [f"{span}; no earlier export of the same length.", "", "| | This export |", "|---|---|",
                *(f"| {n} | {v} |" for n, v in zip(names, values(current)))]
    return [f"{span}, compared with the export for {before['start']} to {before['end']}.", "",
            "| | This export | Previous export |", "|---|---|---|",
            *(f"| {n} | {v} | {old} |" for n, v, old in zip(names, values(current), values(before)))]


def _audience(current: dict) -> list[str]:
    both, only = audience_gaps(current)
    out = ["The 5 largest differences between viewers and followers, in percentage points, and the 5 largest "
           "viewer-only groups. Groups shown as `< 1%` are left out."]
    if both:
        out += ["", "| Group | Value | Viewers | Followers | Difference |", "|---|---|---|---|---|",
                *(f"| {_cell(c)} | {_cell(v)} | {seen}% | {have}% | {seen - have:+d} |" for c, v, seen, have in both)]
    if only:
        out += ["", "| Group | Value not in the follower list | Viewers |", "|---|---|---|",
                *(f"| {_cell(c)} | {_cell(v)} | {seen}% |" for c, v, seen in only)]
    return out


def _needs_note(posts: list[Post], notes_text: str) -> list[str]:
    notes, problems = parse_notes(notes_text)
    out = []
    for p in posts:
        if p.id in problems:
            out.append(f"- {p.id} {p.url}: {problems.pop(p.id)}")
        elif p.id not in notes:
            out.append(f"- {p.id} {p.url}")
    known = {p.id for p in posts}
    problems |= {pid: "no post with this ID in any export yet" for pid in notes if pid not in known}
    out += [f"- {pid}: {problem}" for pid, problem in sorted(problems.items())]
    return out or ["None."]


def render_page(snapshots: list[dict], notes_text: str, today: date) -> str:
    current = latest(snapshots)
    posts = build_posts(snapshots)
    kinds = [p.kind for p in posts]
    settled = sum(p.kind == "original" and p.state == "settled" for p in posts)
    lines = [
        "# LinkedIn performance", "",
        f"Latest export: {current['start']} to {current['end']}. Posts known: {len(posts)} "
        f"({kinds.count('original')} original, {kinds.count('repost')} reposts, {kinds.count('unknown')} unknown).",
        "", "## This week", "", *_this_week(snapshots, current),
        "", "## Posts", "",
        "| Posted | Post | Kind | Impressions | vs usual | Engagements /1k | Comments /1k | Followers | Age used |",
        "|---|---|---|---|---|---|---|---|---|", *(_post_row(p, posts) for p in posts),
        "", "## What seems to matter", "",
        f"Needs {PATTERNS_NEED} settled originals; there are {settled}." if settled < PATTERNS_NEED else
        f"There are {settled} settled originals, enough to build the pattern comparisons.",
        "", "## Who sees it", "", *_audience(current),
        "", "## Needs a note", "", *_needs_note(posts, notes_text)]
    meta = {"type": "log", "tags": ["writing", "people"], "updated": today.isoformat(), "summary": SUMMARY}
    return frontmatter.dump(meta, "\n".join(lines) + "\n")
