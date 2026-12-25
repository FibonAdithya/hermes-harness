from datetime import date, datetime, timezone

import pytest

from hermes_wiki.linkedin_export import ExportError, parse_export, post_id, posted_at
from linkedinfixture import DEMO_COLUMNS, POST_COLUMNS, make_export, pid, post_row, url

START, END = date(2026, 12, 19), date(2026, 12, 25)
DAY = date(2026, 12, 20)
A, B = pid(DAY), pid(DAY, 1)


def parsed(tmp_path, **kw):
    return parse_export(make_export(tmp_path / "e.xlsx", start=START, end=END, **kw), "abc")


def test_good_file(tmp_path):
    snap = parsed(tmp_path, posts=[post_row(url(A), DAY)], followers=321, new_followers=[(END, 9), (DAY, 0)])
    assert snap["sha256"] == "abc"
    assert (snap["start"], snap["end"]) == ("2026-12-19", "2026-12-25")
    assert snap["account"] == {"impressions": 1500, "members_reached": 900, "followers": 321}
    assert snap["daily"] == [{"date": "2026-12-25", "impressions": 200, "engagements": 10}]
    assert snap["new_followers"] == [{"date": "2026-12-25", "count": 9}, {"date": "2026-12-20", "count": 0}]
    assert snap["posts"] == [{
        "id": A, "url": url(A), "published": "2026-12-20", "type": "Text", "impressions": 100,
        "in_network": "60%", "out_of_network": "40%", "members_reached": 80, "followers_gained": 1,
        "profile_viewers": 2, "reactions": 3, "comments": 4, "reposts": 5, "saves": 6, "sends": 7,
        "button_engagements": 0}]
    assert snap["viewers_demo"] == [["Seniority", "Senior", "20%"]]


def test_reordered_columns(tmp_path):
    row = post_row(url(A), DAY)
    good = parsed(tmp_path, posts=[row])
    other = parsed(tmp_path, sheets={"MOST RECENT POSTS": [POST_COLUMNS[::-1], row[::-1]]})
    assert other["posts"] == good["posts"] != []


def test_top_tables_merge_by_id(tmp_path):
    snap = parsed(tmp_path, top=([(url(A), DAY, 5)], [(url(B), DAY, 7), (url(A), DAY, 50)]))
    by_id = {t["id"]: t for t in snap["top"]}
    assert len(snap["top"]) == 2
    assert by_id[A] == {"id": A, "url": url(A), "published": "2026-12-20", "engagements": 5, "impressions": 50}
    assert by_id[B]["engagements"] is None and by_id[B]["impressions"] == 7


def test_week_without_posts(tmp_path):
    snap = parsed(tmp_path)
    assert snap["posts"] == [] and snap["top"] == []


def test_blank_figure_is_none_and_zero_stays_zero(tmp_path):
    post = parsed(tmp_path, posts=[post_row(url(A), DAY, Saves="", Sends="0")])["posts"][0]
    assert post["saves"] is None
    assert post["sends"] == 0


def test_number_with_commas(tmp_path):
    assert parsed(tmp_path, posts=[post_row(url(A), DAY, Impressions="12,345")])["posts"][0]["impressions"] == 12345


def test_demographics_keep_strings(tmp_path):
    assert ["Company", "Acme", "< 1%"] in parsed(tmp_path)["followers_demo"]


@pytest.mark.parametrize("sheets, message", [
    ({"FOLLOWERS": None}, "missing sheet FOLLOWERS"),
    ({"MOST RECENT POSTS": [["Post URL", "Impressions"]]}, "MOST RECENT POSTS: missing column Post Publish Date"),
    ({"ENGAGEMENT": [["Date", "Impressions", "Engagements"], ["25.12.2026", "1", "0"]]},
     "ENGAGEMENT: bad date '25.12.2026'"),
    ({"ENGAGEMENT": [["Date", "Impressions", "Engagements"], ["12/25/2026", "many", "0"]]},
     "ENGAGEMENT: bad number 'many'"),
    ({"DISCOVERY": [["Overall Performance", "last week"], ["Impressions", "1"], ["Members reached", "1"]]},
     "DISCOVERY: bad date range 'last week'"),
    ({"DISCOVERY": [["Overall Performance", "12/19/2026 - 12/25/2026"], ["Impressions", "1"]]},
     "DISCOVERY: missing row Members reached"),
    ({"FOLLOWERS": [["Date", "New followers"]]}, "FOLLOWERS: missing row Total followers"),
    ({"TOP POSTS": [["Post URL", "Post Publish Date", "Engagements"]]}, "TOP POSTS: missing column Impressions"),
])
def test_rejects(tmp_path, sheets, message):
    with pytest.raises(ExportError) as e:
        parsed(tmp_path, sheets=sheets)
    assert str(e.value) == message


def test_long_bad_cell_is_cut(tmp_path):
    with pytest.raises(ExportError) as e:
        parsed(tmp_path, posts=[post_row(url(A), DAY, Saves="x" * 500)])
    assert len(str(e.value)) < 100
    with pytest.raises(ExportError) as e:
        post_id("https://example.com/" + "x" * 500)
    assert len(str(e.value)) < 100


def test_not_a_workbook(tmp_path):
    path = tmp_path / "e.xlsx"
    path.write_text("not a zip")
    with pytest.raises(ExportError, match="^not a readable xlsx file$"):
        parse_export(path, "abc")


def test_blank_impressions_rejected(tmp_path):
    with pytest.raises(ExportError) as e:
        parsed(tmp_path, posts=[post_row(url(A), DAY, Impressions="")])
    assert str(e.value) == "MOST RECENT POSTS: bad number ''"


def test_post_id():
    assert post_id("https://www.linkedin.com/posts/x_y-share-7000000000000000001-Ab") == "7000000000000000001"
    assert post_id("https://www.linkedin.com/feed/update/urn:li:activity:7000000000000000002") == "7000000000000000002"
    with pytest.raises(ExportError) as e:
        post_id("https://example.com/x")
    assert str(e.value) == "no post id in 'https://example.com/x'"


def test_posted_at():
    p = pid(date(2026, 12, 20))
    assert posted_at(p, date(2026, 12, 20)) == datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
    assert posted_at(p, date(2026, 12, 21)) is not None
    assert posted_at(p, date(2026, 12, 22)) is None
    assert posted_at("9" * 40, date(2026, 12, 20)) is None  # far outside any real date


@pytest.mark.parametrize("pct", ["20.5%", "", "about 3%"])
def test_unreadable_percentage_rejected(tmp_path, pct):
    with pytest.raises(ExportError) as e:
        parsed(tmp_path, sheets={"CONTENT DEMOGRAPHICS": [DEMO_COLUMNS, ["Seniority", "Senior", pct]]})
    assert str(e.value) == f"CONTENT DEMOGRAPHICS: bad percentage {pct!r}"


def test_blank_post_type_rejected(tmp_path):
    with pytest.raises(ExportError, match="^MOST RECENT POSTS: blank Post type$"):
        parsed(tmp_path, posts=[post_row(url(A), DAY, Post_type="")])
