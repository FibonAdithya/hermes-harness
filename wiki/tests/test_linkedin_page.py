from datetime import date, timedelta

from hermes_wiki import frontmatter, schema
from hermes_wiki.linkedin_page import render_page
from linkedinfixture import pid, url
from test_linkedin_stats import DAY, after, fig, snap

TODAY = date(2027, 1, 4)


def page(*snaps, notes=""):
    return render_page(list(snaps), notes, TODAY)


def section(text, name):
    return text.split(f"\n## {name}\n", 1)[1].split("\n## ", 1)[0].strip()


def rows(text):
    """Post ID to the cells of its table row."""
    out = {}
    for line in section(text, "Posts").splitlines()[2:]:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        out[cells[1].rsplit("-share-", 1)[1].split("-")[0]] = cells
    return out


def note(p):
    return f"## {p}\n- url: x\n- topic: maths\n- hook: claim\n\n"


def test_page_is_private_and_well_formed():
    top = {"id": pid(DAY, 5), "url": url(pid(DAY, 5)), "published": DAY.isoformat(), "engagements": 1,
           "impressions": 2}
    text = page(snap(after(8), [fig(DAY), fig(DAY, 1, type="Repost"), fig(DAY, 2)], top=[top]))
    meta, body = frontmatter.parse(text)
    assert meta["type"] == "log" and meta["updated"] == "2027-01-04" and meta["summary"]
    assert meta["tags"] == ["writing", "people"]
    assert schema.is_private(meta, {"writing", "people"})
    lines = body.splitlines()
    assert lines[0] == "# LinkedIn performance"
    assert lines[2] == ("Latest export: 2026-11-03 to 2026-11-09. "
                        "Posts known: 4 (2 original, 1 reposts, 1 unknown).")
    assert [ln[3:] for ln in lines if ln.startswith("## ")] == [
        "This week", "Posts", "What seems to matter", "Who sees it", "Needs a note"]


def test_no_previous_export_is_said():
    assert "no earlier export of the same length" in section(page(snap(after(8))), "This week")


def test_this_week_shows_previous():
    now, before = snap(after(20)), snap(after(6))
    now["account"] = {"impressions": 1234, "members_reached": 0, "followers": 77}
    before["account"] = {"impressions": 5678, "members_reached": 345, "followers": 66}
    now["new_followers"] = [{"date": "2026-11-20", "count": 4}, {"date": "2026-11-21", "count": 5}]
    before["new_followers"] = [{"date": "2026-11-06", "count": 2}]
    text = section(page(before, now), "This week")
    assert "| Impressions | 1234 | 5678 |" in text
    assert "| Members reached | 0 | 345 |" in text
    assert "| New followers | 9 | 2 |" in text
    assert "2026-11-01 to 2026-11-07" in text and "2026-11-15 to 2026-11-21" in text
    assert "no earlier export" not in text


def test_vs_usual_wording():
    old = [fig(DAY + timedelta(days=i), impressions=100, comments=1, reactions=0) for i in range(5)]
    settled = fig(after(10), impressions=180, comments=0, reactions=0)
    growing = fig(after(28))
    repost = fig(after(9), type="Repost")
    gone = fig(after(15))
    top = {"id": pid(after(1), 7), "url": url(pid(after(1), 7)), "published": after(1).isoformat(),
           "engagements": 1, "impressions": 2}
    text = page(snap(after(17), [gone]), snap(after(30), [*old, settled, growing, repost], top=[top]))
    cells = rows(text)
    assert cells[settled["id"]][4] == "1.8x"
    assert cells[settled["id"]][6] == "0.0 (0.0x)"
    assert cells[old[4]["id"]][4] == "not enough posts for a baseline (4 of 5)"
    assert cells[repost["id"]][4] == "not enough posts for a baseline (0 of 5)"
    assert cells[growing["id"]][4] == "still growing"
    assert cells[gone["id"]][4] == "left the export before 7 days"
    assert cells[top["id"]][4] == "total for the export's dates only"
    assert cells[settled["id"]][0] == "2026-11-11 12:00"
    assert cells[settled["id"]][8] == "20 days"


def test_zero_usual_shows_no_ratio():
    old = [fig(DAY + timedelta(days=i), impressions=0, followers_gained=0) for i in range(5)]
    new = fig(after(10), impressions=50, followers_gained=3)
    cells = rows(page(snap(after(30), [*old, new])))[new["id"]]
    assert cells[7] == "3"
    assert cells[4] == "-"


def test_none_renders_as_dash_and_zero_as_zero():
    post = fig(DAY, comments=None, followers_gained=0)
    cells = rows(page(snap(after(8), [post])))[post["id"]]
    assert cells[5:8] == ["-", "-", "0"]


def test_date_alone_when_the_id_gives_no_time():
    post = {**fig(DAY), "published": after(4).isoformat()}
    assert rows(page(snap(after(20), [post])))[post["id"]][0] == "2026-11-05"


def test_label_cannot_break_the_table():
    post = fig(DAY, slug="a|b [c]" + "x" * 100)
    line = section(page(snap(after(8), [post])), "Posts").splitlines()[2]
    label = line.split("[", 1)[1].split("]", 1)[0]
    assert label.startswith("a b  c") and len(label) == 60
    # the URL is LinkedIn's own; a bar in it is escaped as %7C
    assert len(line.strip().strip("|").split("|")) == 9


def test_needs_a_note():
    noted, plain, bad = (fig(DAY, n) for n in range(3))
    stray = pid(after(3))
    text = section(page(snap(after(8), [noted, plain, bad]),
                        notes=note(noted["id"]) + note(bad["id"]).replace("maths", "cooking")
                        + note(stray).replace("claim", "shout")), "Needs a note")
    assert text.splitlines() == [
        f"- {bad['id']} {bad['url']}: unknown topic 'cooking'",
        f"- {plain['id']} {plain['url']}",
        f"- {stray}: unknown hook 'shout'"]
    assert section(page(snap(after(8), [noted]), notes=note(noted["id"])), "Needs a note") == "None."


def test_settled_originals_count():
    figs = [fig(DAY, n) for n in range(10)] + [fig(DAY, 20, type="Repost"), fig(after(20))]
    for n, sentence in ((9, "Needs 10 settled originals; there are 9."),
                        (10, "There are 10 settled originals, enough to build the pattern comparisons.")):
        text = page(snap(after(22), figs[10 - n:]))
        assert section(text, "What seems to matter") == sentence


def test_who_sees_it():
    s = snap(after(8), fdemo=[["Industry", "Banking", "30%"]],
             vdemo=[["Industry", "Banking", "20%"], ["Industry", "Software | [x]", "8%"]])
    text = section(page(s), "Who sees it")
    assert "5 largest differences" in text and "5 largest viewer-only groups" in text
    assert "| Industry | Banking | 20% | 30% | -10 |" in text
    assert "| Industry | Software    x  | 8% |" in text


def test_same_input_same_page():
    snaps = [snap(after(d), [fig(DAY), fig(after(3))], days=k) for d, k in ((8, 7), (8, 365), (15, 7), (1, 7))]
    assert page(*snaps) == page(*snaps[::-1]) == page(snaps[2], snaps[0], snaps[3], snaps[1])


def test_note_for_an_unknown_post_is_listed():
    known = fig(DAY)
    stray = pid(after(3))
    text = section(page(snap(after(8), [known]), notes=note(known["id"]) + note(stray)), "Needs a note")
    assert text == f"- {stray}: no post with this ID in any export yet"
