"""Read one LinkedIn analytics export (xlsx) into a snapshot dict.

Sheets and columns are found by name, never by position. Anything missing or unreadable
rejects the whole file, so a changed format cannot store wrong numbers.
"""
import re
import warnings
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

SHEETS = ("DISCOVERY", "ENGAGEMENT", "MOST RECENT POSTS", "TOP POSTS", "FOLLOWERS", "AUDIENCE DEMOGRAPHICS",
          "CONTENT DEMOGRAPHICS")
URL, PUBLISHED = "Post URL", "Post Publish Date"
# optional figures of a post: snapshot field -> column
_FIGURES = {"members_reached": "Members reached", "followers_gained": "Followers gained",
            "profile_viewers": "Profile viewers", "reactions": "Reactions", "comments": "Comments",
            "reposts": "Reposts", "saves": "Saves", "sends": "Sends",
            "button_engagements": "Custom button engagements"}
_SHOWN_MAX = 40  # the reason becomes a todo detail, which has a length limit

_POST_ID = re.compile(r"(?:share|activity|ugcPost)[-:](\d{10,})")
_DATE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
_NUMBER = re.compile(r"\d+|\d{1,3}(?:,\d{3})+", re.ASCII)
_PERCENT = re.compile(r"(?:< ?)?\d+%", re.ASCII)
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class ExportError(Exception):
    pass


def _shown(text: str) -> str:
    return repr(text if len(text) <= _SHOWN_MAX else text[:_SHOWN_MAX] + "...")


def post_id(url: str) -> str:
    m = _POST_ID.search(url)
    if m is None:
        raise ExportError(f"no post id in {_shown(url)}")
    return m.group(1)


def posted_at(pid: str, published: date) -> datetime | None:
    """The posting time held in the ID, or None when it is over a day from the publish date.

    LinkedIn does not document that `id >> 22` is milliseconds since 1970, hence the check.
    """
    try:
        when = _EPOCH + timedelta(milliseconds=int(pid) >> 22)
    except OverflowError:
        return None
    return when if abs((when.date() - published).days) <= 1 else None


def _number(sheet: str, text: str) -> int:
    if not _NUMBER.fullmatch(text):
        raise ExportError(f"{sheet}: bad number {_shown(text)}")
    return int(text.replace(",", ""))


def _optional(sheet: str, text: str) -> int | None:
    return None if text == "" else _number(sheet, text)


def _date(sheet: str, text: str) -> str:
    m = _DATE.fullmatch(text)
    try:
        return date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except (AttributeError, ValueError):
        raise ExportError(f"{sheet}: bad date {_shown(text)}") from None


def _read(path: Path) -> dict[str, list[list[str]]]:
    """Sheet name to rows of stripped strings; blank cells are ""."""
    import openpyxl  # imported here: only the laptop has it

    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Workbook contains no default style")
            book = openpyxl.load_workbook(path, data_only=True)
        return {ws.title: [["" if c is None else str(c).strip() for c in row]
                           for row in ws.iter_rows(values_only=True)] for ws in book.worksheets}
    except Exception:  # openpyxl raises many types; one that escaped would stop every hourly run
        raise ExportError("not a readable xlsx file") from None


def _table(sheet: str, rows: list[list[str]], columns: tuple[str, ...]) -> list[dict[str, str]]:
    """Rows below the header (the first of `rows`) as dicts of the wanted columns; blank rows are skipped."""
    header = rows[0] if rows else []
    for c in columns:
        if c not in header:
            raise ExportError(f"{sheet}: missing column {c}")
    at = {c: header.index(c) for c in columns}
    return [{c: row[i] for c, i in at.items()} for row in rows[1:] if any(row)]


def _labelled(sheet: str, rows: list[list[str]], label: str, *, prefix: bool = False) -> str:
    """The second cell of the row whose first cell is `label` (or starts with it)."""
    for row in rows:
        if len(row) > 1 and (row[0].startswith(label) if prefix else row[0] == label):
            return row[1]
    raise ExportError(f"{sheet}: missing row {label}")


def _posts(rows: list[list[str]]) -> list[dict]:
    sheet = "MOST RECENT POSTS"
    in_net, out_net = "Impressions (in-network)", "Impressions (out-of-network)"
    columns = (URL, PUBLISHED, "Post type", "Impressions", in_net, out_net, *_FIGURES.values())
    out = []
    for r in _table(sheet, rows, columns):
        if not r["Post type"]:
            raise ExportError(f"{sheet}: blank Post type")
        out.append({"id": post_id(r[URL]), "url": r[URL], "published": _date(sheet, r[PUBLISHED]),
                    "type": r["Post type"], "impressions": _number(sheet, r["Impressions"]),
                    "in_network": r[in_net] or None, "out_of_network": r[out_net] or None,
                    **{field: _optional(sheet, r[column]) for field, column in _FIGURES.items()}})
    return out


def _top(rows: list[list[str]]) -> list[dict]:
    """Merge the two side-by-side tables (by engagements, by impressions) by post ID."""
    sheet = "TOP POSTS"
    figures = ("Engagements", "Impressions")
    head = next((i for i, row in enumerate(rows) if all(f in row for f in figures)), None)
    if head is None:
        absent = [f for f in figures if not any(f in row for row in rows)]
        raise ExportError(f"{sheet}: missing column {(absent or figures)[0]}")
    header, merged = rows[head], {}
    for figure in figures:
        col = header.index(figure)
        near = {}
        for name in (URL, PUBLISHED):
            left = [i for i in range(col) if header[i] == name]
            if not left:
                raise ExportError(f"{sheet}: missing column {name}")
            near[name] = left[-1]
        for row in rows[head + 1:]:
            url, published, count = row[near[URL]], row[near[PUBLISHED]], row[col]
            if not (url or published or count):
                continue  # this table is shorter than the other one
            pid = post_id(url)
            entry = merged.setdefault(pid, {"id": pid, "url": url, "published": _date(sheet, published),
                                            "engagements": None, "impressions": None})
            entry[figure.lower()] = _number(sheet, count)
    return list(merged.values())


def _demographics(sheet: str, rows: list[list[str]]) -> list[list[str]]:
    columns = ("Top Demographics", "Value", "Percentage")
    out = [[r[c] for c in columns] for r in _table(sheet, rows, columns)]
    for *_, pct in out:
        if not _PERCENT.fullmatch(pct):
            raise ExportError(f"{sheet}: bad percentage {_shown(pct)}")
    return out


def parse_export(path: Path, sha256: str) -> dict:
    book = _read(path)
    for name in SHEETS:
        if name not in book:
            raise ExportError(f"missing sheet {name}")
    discovery, followers = book["DISCOVERY"], book["FOLLOWERS"]
    span = _labelled("DISCOVERY", discovery, "Overall Performance")
    ends = span.split(" - ")
    if len(ends) != 2:
        raise ExportError(f"DISCOVERY: bad date range {_shown(span)}")
    start, end = (_date("DISCOVERY", x) for x in ends)
    if start > end:
        raise ExportError(f"DISCOVERY: bad date range {_shown(span)}")
    total = _labelled("FOLLOWERS", followers, "Total followers", prefix=True)
    head = next((i for i, row in enumerate(followers) if "Date" in row), len(followers))
    return {
        "sha256": sha256, "start": start, "end": end,
        "account": {
            "impressions": _number("DISCOVERY", _labelled("DISCOVERY", discovery, "Impressions")),
            "members_reached": _number("DISCOVERY", _labelled("DISCOVERY", discovery, "Members reached")),
            "followers": _number("FOLLOWERS", total)},
        "daily": [{"date": _date("ENGAGEMENT", r["Date"]),
                   "impressions": _number("ENGAGEMENT", r["Impressions"]),
                   "engagements": _number("ENGAGEMENT", r["Engagements"])}
                  for r in _table("ENGAGEMENT", book["ENGAGEMENT"], ("Date", "Impressions", "Engagements"))],
        "new_followers": [{"date": _date("FOLLOWERS", r["Date"]), "count": _number("FOLLOWERS", r["New followers"])}
                          for r in _table("FOLLOWERS", followers[head:], ("Date", "New followers"))],
        "posts": _posts(book["MOST RECENT POSTS"]),
        "top": _top(book["TOP POSTS"]),
        "followers_demo": _demographics("AUDIENCE DEMOGRAPHICS", book["AUDIENCE DEMOGRAPHICS"]),
        "viewers_demo": _demographics("CONTENT DEMOGRAPHICS", book["CONTENT DEMOGRAPHICS"]),
    }
