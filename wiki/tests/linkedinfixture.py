"""Synthetic LinkedIn analytics exports. Every cell is a string, as in the real file."""
from datetime import date, datetime, timezone
from pathlib import Path

import openpyxl

POST_COLUMNS = ["Post URL", "Post Publish Date", "Post type", "Impressions", "Impressions (in-network)",
                "Impressions (out-of-network)", "Members reached", "Followers gained", "Profile viewers",
                "Reactions", "Comments", "Reposts", "Saves", "Sends", "Custom button engagements"]
DEMO_COLUMNS = ["Top Demographics", "Value", "Percentage"]


def us(d: date) -> str:
    return f"{d.month}/{d.day}/{d.year}"


def pid(published: date, n: int = 0) -> str:
    """A post ID that decodes to 12:00 UTC on `published` plus n milliseconds."""
    noon = datetime(published.year, published.month, published.day, 12, tzinfo=timezone.utc)
    return str((int(noon.timestamp()) * 1000 + n) << 22)


def url(post: str, slug: str = "some-post") -> str:
    return f"https://www.linkedin.com/posts/someone_{slug}-share-{post}-AbCd"


def post_row(post_url: str, published: date, **cells: str) -> list[str]:
    """A MOST RECENT POSTS row; `cells` replaces a column by its header with spaces as underscores."""
    row = {"Post URL": post_url, "Post Publish Date": us(published), "Post type": "Text", "Impressions": "100",
           "Impressions (in-network)": "60%", "Impressions (out-of-network)": "40%", "Members reached": "80",
           "Followers gained": "1", "Profile viewers": "2", "Reactions": "3", "Comments": "4", "Reposts": "5",
           "Saves": "6", "Sends": "7", "Custom button engagements": "0"}
    for key, value in cells.items():
        name = key.replace("_", " ")
        assert name in row, name
        row[name] = value
    return [row[c] for c in POST_COLUMNS]


def make_export(path, *, start: date, end: date, posts=(), top=(), followers=100, new_followers=None,
                sheets=None) -> Path:
    """`posts` are post_row lists. `top` is (by engagements, by impressions), two lists of (url, date, count)."""
    engaged, seen = top or ((), ())
    top_rows = [["Maximum of 50 posts available"], [],
                ["Post URL", "Post Publish Date", "Engagements", "", "Post URL", "Post Publish Date", "Impressions"]]
    for i in range(max(len(engaged), len(seen))):
        cells = [[u, us(d), str(n)] if (u, d, n) != ("", None, "") else [""] * 3
                 for u, d, n in (t[i] if i < len(t) else ("", None, "") for t in (engaged, seen))]
        top_rows.append(cells[0] + [""] + cells[1])
    content = {
        "DISCOVERY": [["Overall Performance", f"{us(start)} - {us(end)}"], ["Impressions", "1,500"],
                      ["Members reached", "900"]],
        "ENGAGEMENT": [["Date", "Impressions", "Engagements"], [us(end), "200", "10"]],
        "MOST RECENT POSTS": [POST_COLUMNS, *posts],
        "TOP POSTS": top_rows,
        "FOLLOWERS": [[f"Total followers on {us(end)}", str(followers)], [], ["Date", "New followers"],
                      *([us(d), str(n)] for d, n in (new_followers or [(end, 3)]))],
        "AUDIENCE DEMOGRAPHICS": [DEMO_COLUMNS, ["Seniority", "Senior", "30%"], ["Company", "Acme", "< 1%"]],
        "CONTENT DEMOGRAPHICS": [DEMO_COLUMNS, ["Seniority", "Senior", "20%"]],
    }
    content.update(sheets or {})
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in content.items():
        if rows is None:
            continue
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    path = Path(path)
    wb.save(path)
    return path
