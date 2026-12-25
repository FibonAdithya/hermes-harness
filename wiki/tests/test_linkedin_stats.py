from datetime import date, timedelta

from hermes_wiki.linkedin_stats import (Usual, audience_gaps, build_posts, latest, metrics, previous, usual)
from linkedinfixture import pid, url

DAY = date(2026, 11, 1)


def fig(published, n=0, impressions=100, type="Text", slug="some-post", **kw):
    p = pid(published, n)
    return {"id": p, "url": url(p, slug), "published": published.isoformat(), "type": type,
            "impressions": impressions, "in_network": None, "out_of_network": None, "members_reached": 1,
            "followers_gained": 0, "profile_viewers": 0, "reactions": 1, "comments": 1, "reposts": 0,
            "saves": 0, "sends": 0, "button_engagements": 0, **kw}


def snap(end, posts=(), top=(), days=7, sha=None, fdemo=(), vdemo=()):
    return {"sha256": sha or f"{end}-{days}", "start": (end - timedelta(days=days - 1)).isoformat(),
            "end": end.isoformat(), "account": {"impressions": 1, "members_reached": 1, "followers": 1},
            "daily": [], "new_followers": [], "posts": list(posts), "top": list(top),
            "followers_demo": list(fdemo), "viewers_demo": list(vdemo)}


def after(days):
    return DAY + timedelta(days=days)


def test_age_six_is_growing_and_seven_is_settled():
    for age, state in ((6, "growing"), (7, "settled")):
        (post,) = build_posts([snap(after(age), [fig(DAY)])])
        assert (post.age, post.state) == (age, state)


THREE = [snap(after(3), [fig(DAY, impressions=10)]), snap(after(9), [fig(DAY, impressions=20)]),
         snap(after(16), [fig(DAY, impressions=30)])]


def test_settled_uses_first_snapshot_at_or_past_seven_days():
    (post,) = build_posts(THREE)
    assert (post.figures["impressions"], post.age, post.state) == (20, 9, "settled")


def test_snapshot_order_in_the_list_does_not_matter():
    assert build_posts(THREE[::-1]) == build_posts(THREE)


def test_growing_uses_the_newest_figures():
    (post,) = build_posts([snap(after(5), [fig(DAY, impressions=9)]), snap(after(2), [fig(DAY, impressions=4)])])
    assert (post.figures["impressions"], post.age, post.state) == (9, 5, "growing")


def test_left_before_settling():
    (post,) = build_posts([snap(after(2), [fig(DAY)]), snap(after(9))])
    assert (post.state, post.age) == ("left", 2)


def test_range_only_post():
    p = pid(DAY)
    top = {"id": p, "url": url(p), "published": DAY.isoformat(), "engagements": None}
    (post,) = build_posts([snap(after(30), top=[{**top, "impressions": 7}]),
                           snap(after(23), top=[{**top, "impressions": 5}])])
    assert (post.kind, post.state, post.figures) == ("unknown", "range_only", {"impressions": 7})


def test_top_figures_never_replace_lifetime_figures():
    p = pid(DAY)
    top = {"id": p, "url": url(p), "published": DAY.isoformat(), "engagements": 1, "impressions": 7}
    (post,) = build_posts([snap(after(8), [fig(DAY, impressions=70)]), snap(after(15), top=[top])])
    assert (post.figures["impressions"], post.state) == (70, "settled")


def test_post_in_two_exports_ending_the_same_day_appears_once():
    week = snap(after(8), [fig(DAY, impressions=1)])
    year = snap(after(8), [fig(DAY, impressions=2)], days=365)
    for order in ([week, year], [year, week]):
        (post,) = build_posts(order)
        assert post.figures["impressions"] == 1


def posts_with(impressions, **kw):
    """Settled posts a day apart, oldest first, plus the newest one with 999 impressions."""
    figs = [fig(DAY + timedelta(days=i), impressions=n, **kw) for i, n in enumerate(impressions)]
    figs.append(fig(DAY + timedelta(days=len(impressions)), impressions=999))
    return build_posts([snap(after(60), figs)])


def test_baseline_needs_five():
    posts = posts_with([10, 20, 30, 40])
    assert usual(posts[0], posts) == Usual(4, None)
    posts = posts_with([10, 20, 30, 40, 1000])
    base = usual(posts[0], posts)
    assert (base.n, base.medians["impressions"]) == (5, 30)


def test_baseline_uses_ten_newest():
    posts = posts_with(range(1, 13))
    base = usual(posts[0], posts)
    assert (base.n, base.medians["impressions"]) == (10, 7.5)


def test_baseline_metric_needs_five_known_values():
    posts = posts_with([10, 20, 30, 40, 50], followers_gained=None)
    base = usual(posts[0], posts)
    assert base.medians["followers_gained"] is None
    assert base.medians["impressions"] == 30
    snapshot = snap(after(60), [fig(DAY + timedelta(days=i), followers_gained=None if i == 0 else 2)
                                for i in range(6)])
    posts = build_posts([snapshot])
    assert usual(posts[0], posts).medians["followers_gained"] is None  # 4 known of 5


def test_baseline_ignores_reposts_newer_posts_and_unsettled():
    end = after(30)
    target = fig(after(10))
    figs = [fig(after(1)), fig(after(2)), fig(after(3), type="Repost"), target, fig(after(11))]
    left = snap(after(6), [fig(after(4))])  # seen at age 2 only
    posts = build_posts([snap(end, figs), left])
    post = next(p for p in posts if p.id == target["id"])
    assert usual(post, posts) == Usual(2, None)
    assert next(p for p in posts if p.id == pid(after(3))).kind == "repost"


def test_metrics():
    f = {"impressions": 2000, "reactions": 6, "comments": 2, "reposts": 0, "saves": 1, "sends": 1,
         "followers_gained": 3}
    assert metrics(f) == {"impressions": 2000, "engagements_per_1k": 5.0, "comments_per_1k": 1.0,
                          "followers_gained": 3}
    none = metrics({**f, "impressions": 0})
    assert none["engagements_per_1k"] is None and none["comments_per_1k"] is None and none["impressions"] == 0
    part = metrics({**f, "saves": None})
    assert part["engagements_per_1k"] is None and part["comments_per_1k"] == 1.0


def test_latest_prefers_shorter_range_on_a_tie():
    week, year, old = snap(after(30)), snap(after(30), days=365), snap(after(23))
    assert latest([week, year, old]) is week
    assert latest([old, year, week]) is week
    assert latest([]) is None


def test_previous_same_length_and_not_overlapping():
    now = snap(after(30))
    touching, overlapping, longer = snap(after(23)), snap(after(24)), snap(after(22), days=28)
    older = snap(after(16))
    assert previous([older, overlapping, longer, touching, now], now) is touching
    assert previous([overlapping, longer, now], now) is None


def test_audience_gaps():
    followers = [["Seniority", "Senior", "30%"], ["Seniority", "Entry", "10%"], ["Job title", "Founder", "< 1%"],
                 ["Location", "Leeds", "50%"], ["Industry", "Banking", "5%"]]
    viewers = [["Seniority", "Senior", "20%"], ["Seniority", "Entry", "13%"], ["Job title", "Founder", "4%"],
               ["Job title", "Analyst", "6%"], ["Job title", "Clerk", "< 1%"], ["Location", "Leeds", "1%"],
               ["Industry", "Banking", "< 1%"], ["Industry", "Software", "8%"]]
    assert audience_gaps(snap(after(1), fdemo=followers, vdemo=viewers)) == (
        [("Seniority", "Senior", 20, 30), ("Seniority", "Entry", 13, 10)],
        [("Industry", "Software", 8), ("Job title", "Analyst", 6)])


def test_audience_gaps_keeps_five_of_each():
    followers = [["Industry", f"f{i}", "10%"] for i in range(7)]
    viewers = [["Industry", f"f{i}", f"{10 + i}%"] for i in range(7)] + [
        ["Industry", f"v{i}", f"{i + 1}%"] for i in range(7)]
    both, only = audience_gaps(snap(after(1), fdemo=followers, vdemo=viewers))
    assert [g[1] for g in both] == ["f6", "f5", "f4", "f3", "f2"]
    assert [g[1] for g in only] == ["v6", "v5", "v4", "v3", "v2"]


def test_label():
    (post,) = build_posts([snap(after(8), [fig(DAY, slug="maths-is-fun")])])
    assert post.label == "maths is fun"
    urn = f"https://www.linkedin.com/feed/update/urn:li:activity:{pid(DAY)}"
    (post,) = build_posts([snap(after(8), [fig(DAY, url=urn)])])
    assert post.label == pid(DAY)
