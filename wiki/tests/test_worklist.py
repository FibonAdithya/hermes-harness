import json
import subprocess
import sys
from datetime import date

from hermes_wiki import worklist
from wikifixture import build_wiki

TODAY = date(2026, 10, 26)


def _page(n, fm="type: topic\ntags: [ops]\nupdated: 2026-10-01\n", word="word"):
    head = f"---\n{fm}---\n" if fm else ""
    return head + " ".join([word] * n) + "\n"


def _note(created, kind="fact", tags="[ops]", body="Plain note text.", extra=""):
    return (f"---\nkind: {kind}\nsource: claude-laptop\ntags: {tags}\ncreated: {created}\n"
            f"verified: yes\n{extra}---\n{body}\n")


NOTE_A = "claude-laptop/2026-10-02-fact-0a1b2c3d.md"
NOTE_B = "claude-laptop/2026-10-01-fact-1a2b3c4d.md"


def make(tmp_path, **kw):
    extra = {
        "roundup": _page(1600, "type: log\ntags: [ops]\nupdated: 2026-10-01\n"),
        "nofm": _page(2000, fm=""),
        "exact": _page(1500),
        "due": _page(3, "type: topic\ntags: [ops]\nupdated: 2026-10-01\nreview_by: 2026-10-25\n"),
        "today": _page(3, "type: topic\ntags: [ops]\nupdated: 2026-10-01\nreview_by: 2026-10-26\n"),
        "beta": ("---\ntype: decision\ntags: [cost]\nupdated: 2026-10-20\n---\n"
                 "Beta records a single deploy choice. See [[nonexistent]].\n"),
    }
    unindexed = {"big": _page(1501)}
    inbox = {
        NOTE_A: _note("2026-10-02", body="The alpha deploy pipeline needs the droplet moved.",
                      extra="suggest_tags: [newtag, other]\n"),
        NOTE_B: _note("2026-10-01", tags="[bogus]", extra="suggest_tags: [newtag]\n"),
    }
    return build_wiki(tmp_path / "wiki", extra_pages=extra, unindexed=unindexed, inbox=inbox, **kw)


def run(tmp_path, **kw):
    return worklist.build(make(tmp_path), TODAY, **kw)


def test_notes_oldest_first_and_limited(tmp_path):
    w = run(tmp_path, note_limit=1)
    assert [n["path"] for n in w["notes"]] == ["inbox/" + NOTE_B]
    assert w["notes_remaining"] == 2


def test_notes_sorted_by_created_then_path(tmp_path):
    w = run(tmp_path)
    assert [n["path"] for n in w["notes"]]== [
        "inbox/" + NOTE_B, "inbox/" + NOTE_A, "inbox/claude-laptop/x.md"]
    assert all(set(n) == {"path", "meta", "body", "related", "invalid"} for n in w["notes"])


def test_invalid_notes_listed_not_dropped(tmp_path):
    w = run(tmp_path)
    by = {n["path"]: n for n in w["notes"]}
    assert any("bogus" in e for e in by["inbox/" + NOTE_B]["invalid"])
    assert by["inbox/" + NOTE_A]["invalid"] == []
    assert by["inbox/claude-laptop/x.md"]["invalid"]


def test_note_without_frontmatter(tmp_path):
    root = make(tmp_path)
    (root / "inbox/claude-laptop/plain.md").write_text("just text\n")
    w = worklist.build(root, TODAY)
    n = next(n for n in w["notes"] if n["path"].endswith("plain.md"))
    assert n["meta"] == {} and n["invalid"] == ["no frontmatter"]


def test_over_cap_boundary_and_log_exempt(tmp_path):
    names = [o["page"] for o in run(tmp_path)["over_cap"]]
    assert "big" in names and "roundup" not in names and "exact" not in names
    assert {"page": "big", "words": 1501} in run(tmp_path / "again")["over_cap"]


def test_backfill_puts_over_cap_first(tmp_path):
    w = run(tmp_path)
    assert w["backfill"][0] == "nofm"
    assert "nofm" not in [o["page"] for o in w["over_cap"]]
    assert "delta" in w["backfill"]
    assert run(tmp_path / "l", backfill_limit=1)["backfill"] == ["nofm"]


def test_infra_never_listed(tmp_path):
    w = run(tmp_path)
    infra = {"index", "CONVENTIONS", "TAGS"}
    assert not infra & {o["page"] for o in w["over_cap"]}
    assert not infra & set(w["backfill"])
    assert not infra & set(w["orphans"])


def test_past_review(tmp_path):
    pr = run(tmp_path)["past_review"]
    assert {"page": "due", "review_by": "2026-10-25"} in pr
    assert "today" not in [p["page"] for p in pr]


def test_lint_finds_broken_link(tmp_path):
    lint = run(tmp_path)["lint"]
    assert len(lint) == 1
    assert lint[0]["page"] == "beta" and "nonexistent" in lint[0]["problem"]


def test_lint_other_problems(tmp_path):
    root = make(tmp_path)
    (root / "badtag.md").write_text("---\ntype: topic\ntags: [zzz]\n---\nx\n")
    (root / "leak.md").write_text("---\ntype: topic\ntags: [ops]\n---\npassword: hunter2\n")
    with open(root / "index.md", "a") as f:
        f.write("- [[ghost]] — gone\n- [[badtag]]\n- [[leak]]\n")
    problems = [(x["page"], x["problem"]) for x in worklist.build(root, TODAY)["lint"]]
    assert any(p == "badtag" and "zzz" in t for p, t in problems)
    assert any(p == "leak" and "password" in t for p, t in problems)
    assert not [p for p, t in problems if p == "index" or "index" in t]


def test_orphans(tmp_path):
    o = run(tmp_path)["orphans"]
    assert "delta" in o and "exact" in o  # exact is linked only from index
    assert "beta" not in o


def test_self_link_does_not_save_orphan(tmp_path):
    root = build_wiki(tmp_path / "w", extra_pages={"solo": _page(2) + "see [[solo]]\n"})
    assert "solo" in worklist.build(root, TODAY)["orphans"]


def test_notes_carry_related_pages(tmp_path):
    w = run(tmp_path)
    n = next(n for n in w["notes"] if n["path"] == "inbox/" + NOTE_A)
    assert "alpha" in n["related"]


def test_tag_proposals(tmp_path):
    assert run(tmp_path)["tag_proposals"] == {"newtag": 2, "other": 1}


def test_cli_worklist_json(tmp_path):
    root = make(tmp_path)
    r = subprocess.run([sys.executable, "-m", "hermes_wiki", "worklist", "--root", str(root),
                        "--today", "2026-10-26"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert set(json.loads(r.stdout)) == {"notes", "notes_remaining", "over_cap", "past_review",
                                         "backfill", "orphans", "tag_proposals", "lint"}


def test_oversized_note_body_truncated_but_validated_in_full(tmp_path):
    root = make(tmp_path)
    big = _note("2026-10-04", body="alpha " + "word " * 1000)
    (root / "inbox/claude-laptop/2026-10-04-fact-3a3b3c3d.md").write_text(big)
    (root / "inbox/claude-laptop/huge.md").write_text(_note("2026-10-05", body="w " * 300000))
    w = worklist.build(root, TODAY)
    n = next(n for n in w["notes"] if n["path"].endswith("3a3b3c3d.md"))
    assert n["body"].endswith("[truncated: 1001 words]")
    assert len(n["body"].split()) < 410
    assert any("exceeds" in e for e in n["invalid"])
    assert len(json.dumps(w)) < 100_000
    huge = next(n for n in w["notes"] if n["path"].endswith("huge.md"))
    assert "[truncated:" in huge["body"]


def test_related_and_validation_only_for_kept_notes(tmp_path, monkeypatch):
    from hermes_wiki import pages
    root = make(tmp_path)
    calls = []
    real = pages.related
    monkeypatch.setattr(pages, "related", lambda *a, **k: calls.append(1) or real(*a, **k))
    w = worklist.build(root, TODAY, note_limit=1)
    assert len(calls) == 1 and w["notes_remaining"] == 2
    assert w["tag_proposals"] == {"newtag": 2, "other": 1}


def test_bad_created_values_sort_last(tmp_path):
    root = make(tmp_path)
    d = root / "inbox/claude-laptop"
    (d / "a.md").write_text(_note('"0"'))
    (d / "b.md").write_text(_note("2026-13-45"))
    (d / "c.md").write_text(_note("9999-99-99"))
    paths = [n["path"] for n in worklist.build(root, TODAY)["notes"]]
    assert paths[:2] == ["inbox/" + NOTE_B, "inbox/" + NOTE_A]
    assert set(paths[2:]) >= {"inbox/claude-laptop/a.md", "inbox/claude-laptop/b.md"}


def test_lint_problem_target_collapsed_and_cut(tmp_path):
    root = make(tmp_path)
    (root / "evil.md").write_text("---\ntype: topic\ntags: [ops]\n---\n[[" + "a\nb " * 3000 + "]]\n")
    with open(root / "index.md", "a") as f:
        f.write("- [[evil]]\n")
    probs = [x["problem"] for x in worklist.build(root, TODAY)["lint"] if x["page"] == "evil"]
    assert len(probs) == 1 and "\n" not in probs[0] and len(probs[0]) < 120


def test_infra_pages_example_links_not_linted(tmp_path):
    # CONVENTIONS.md shows `[[page-name]]` as an example; the curator must not be told to "repair" it.
    root = make(tmp_path)
    (root / "CONVENTIONS.md").write_text("Cross-link with `[[page-name]]`; every entry uses a [[wikilink]].\n")
    problems = [(x["page"], x["problem"]) for x in worklist.build(root, TODAY)["lint"]]
    assert not [p for p in problems if p[0] == "CONVENTIONS"]
    assert any(p == "beta" and "nonexistent" in t for p, t in problems)


def test_lint_flags_malformed_tags(tmp_path):
    root = make(tmp_path)
    pages = {
        "q": '---\ntype: topic\ntags: ["ops"]\n---\nx\n',
        "s": "---\ntype: topic\ntags: ops, hermes\n---\nx\n",
        "u": "---\ntype: topic\ntags: [Ops]\n---\nx\n",
        "fine": "---\ntype: topic\ntags: [ops]\n---\nx\n",
    }
    for name, text in pages.items():
        (root / f"{name}.md").write_text(text)
    with open(root / "index.md", "a") as f:
        f.write("".join(f"- [[{n}]]\n" for n in pages))
    problems = [(x["page"], x["problem"]) for x in worklist.build(root, TODAY)["lint"]]
    bad = {p for p, t in problems if t == "malformed tags"}
    assert bad == {"q", "s", "u"}


def test_emitted_note_is_bounded_in_characters(tmp_path):
    root = make(tmp_path)
    long_token = "y" * 60000
    (root / "inbox/claude-laptop/2026-10-03-fact-5a5b5c5d.md").write_text(
        _note("2026-10-03", body=long_token, extra="session: " + "s" * 30000 + "\n"
              + "suggest_tags: [" + "t" * 900 + "]\n").replace("verified: yes", "verified: " + "v" * 30000))
    w = worklist.build(root, TODAY)
    n = next(n for n in w["notes"] if n["path"].endswith("5a5b5c5d.md"))
    assert n["body"].startswith("y" * 4000) and "y" * 4001 not in n["body"]
    assert n["body"].endswith("[truncated: 60000 characters]")
    assert n["meta"]["verified"] == "v" * 500 + " [truncated]"
    assert n["meta"]["session"] == "s" * 500 + " [truncated]"
    assert n["meta"]["suggest_tags"] == ["t" * 500 + " [truncated]"]
    assert any(e.startswith("body:") for e in n["invalid"])
    assert any(e.startswith("verified:") for e in n["invalid"])
    assert len(json.dumps(n)) < 7000


def test_emitted_note_at_char_cap_is_whole(tmp_path):
    root = make(tmp_path)
    (root / "inbox/claude-laptop/2026-10-03-fact-6a6b6c6d.md").write_text(
        _note("2026-10-03", body="z" * 4000).replace("verified: yes", "verified: " + "v" * 500))
    n = next(n for n in worklist.build(root, TODAY)["notes"] if n["path"].endswith("6a6b6c6d.md"))
    assert n["body"] == "z" * 4000 + "\n"
    assert n["meta"]["verified"] == "v" * 500


def test_emitted_meta_lists_and_errors_are_capped(tmp_path):
    root = make(tmp_path)
    many = ", ".join(f"t{i}" for i in range(100))
    (root / "inbox/claude-laptop/2026-10-03-fact-7a7b7c7d.md").write_text(_note("2026-10-03", tags=f"[{many}]"))
    n = next(n for n in worklist.build(root, TODAY)["notes"] if n["path"].endswith("7a7b7c7d.md"))
    assert n["meta"]["tags"] == [f"t{i}" for i in range(20)] + ["[truncated: 100 items]"]
    assert len(n["invalid"]) == 21 and n["invalid"][-1].startswith("[truncated: ")


def _lint_pages(tmp_path, pages):
    root = make(tmp_path)
    for name, text in pages.items():
        (root / f"{name}.md").write_text(text)
    with open(root / "index.md", "a") as f:
        f.write("".join(f"- [[{n}]]\n" for n in pages))
    return [(x["page"], x["problem"]) for x in worklist.build(root, TODAY)["lint"]]


def test_lint_flags_missing_and_unknown_keys(tmp_path):
    long_key = "k" * 60
    problems = _lint_pages(tmp_path, {
        "notype": "---\ntags: [ops]\n---\nx\n",
        "notags": "---\ntype: topic\n---\nx\n",
        "labels": "---\ntype: topic\ntags: [ops]\nlabels: [health]\n---\nx\n",
        "longkey": f"---\ntype: topic\ntags: [ops]\n{long_key}: 1\n---\nx\n",
        "fine": "---\ntype: topic\ntags: [ops]\nrepos: [a]\nupdated: 2026-10-01\nreview_by: 2027-01-01\n---\nx\n",
    })
    assert ("notype", "missing type") in problems
    assert ("notags", "missing tags") in problems
    assert ("labels", "unknown key: labels") in problems
    assert ("longkey", "unknown key: " + "k" * 40) in problems
    assert not [p for p in problems if p[0] == "fine"]


def test_lint_flags_malformed_and_unknown_type(tmp_path):
    problems = _lint_pages(tmp_path, {
        "people": "---\ntype: people\ntags: [ops]\n---\nx\n",
        "twowords": "---\ntype: how to\ntags: [ops]\n---\nx\n",
        "caps": "---\ntype: Decision\ntags: [ops]\n---\nx\n",
        "kelvin": "---\ntype: Kelvin\ntags: [ops]\n---\nx\n",
        "longtype": "---\ntype: " + "z" * 60 + "\ntags: [ops]\n---\nx\n",
    })
    assert ("people", "unknown type: people") in problems
    assert ("twowords", "malformed type") in problems
    assert ("caps", "malformed type") in problems
    assert ("kelvin", "malformed type") in problems
    assert ("longtype", "unknown type: " + "z" * 40) in problems


def test_lint_key_rules_skip_infra_and_unfrontmattered_pages(tmp_path):
    problems = run(tmp_path)["lint"]
    assert not [x for x in problems if x["problem"].startswith(("missing type", "missing tags", "unknown"))
                and x["page"] in {"index", "TAGS", "CONVENTIONS", "delta", "nofm"}]


def _summary_wiki(tmp_path, generated):
    def page(summary_line):
        return f"---\ntype: topic\ntags: [ops]\n{summary_line}---\nbody\n"
    pages = {
        "none": page(""),
        "empty": page('summary: ""\n'),
        "blank": page('summary: "   "\n'),
        "listed": page("summary: [a, b]\n"),
        "at-max": page(f"summary: {'x' * 300}\n"),
        "over-max": page(f"summary: {'x' * 301}\n"),
        "linked": page("summary: see [[none]] for more\n"),
        "fine": page("summary: A short summary.\n"),
        "bare": "no frontmatter at all\n",
    }
    root = make(tmp_path)
    for name, text in pages.items():
        (root / f"{name}.md").write_text(text)
    if generated:
        (root / "indexes").mkdir()
        (root / "indexes" / "index-ops.md").write_text(
            "---\ntype: topic\ntags: [ops]\n---\n- [[none]]\n- [[linked]]\n")
    return [(x["page"], x["problem"]) for x in worklist.build(root, TODAY)["lint"]
            if x["page"] in pages or x["page"].startswith("indexes/")]


def test_lint_summary_problems(tmp_path):
    problems = _summary_wiki(tmp_path, generated=True)
    assert sorted(problems) == sorted([
        ("none", "missing summary"),
        ("empty", "missing summary"),
        ("blank", "missing summary"),
        ("listed", "missing summary"),
        ("over-max", "summary is 301 characters, over 300"),
        ("linked", "summary contains a [[link]]"),
    ])


def test_no_summary_lint_before_the_migration(tmp_path):
    assert _summary_wiki(tmp_path, generated=False) == []


def _summary_lint(tmp_path, pages):
    """Lint problems of `pages` on a wiki that has a generated subindex; the base wiki's `gamma` is a person page."""
    root = make(tmp_path)
    for name, text in pages.items():
        (root / f"{name}.md").write_text(text)
    (root / "indexes").mkdir()
    (root / "indexes" / "index-ops.md").write_text("# ops\n")
    return {n: [x["problem"] for x in worklist.build(root, TODAY)["lint"] if x["page"] == n] for n in pages}


def _with_summary(summary, fm="type: topic\ntags: [ops]\n"):
    return f'---\n{fm}summary: "{summary}"\n---\nbody\n'


def test_lint_public_summary_that_links_to_a_private_page(tmp_path):
    private = ["summary links to a private page"]
    assert _summary_lint(tmp_path, {
        "direct": _with_summary("notes on [[gamma]]"),
        "alias": _with_summary("notes on [[gamma|a friend]]"),
        "heading": _with_summary("notes on [[gamma#Work]]"),
        "second": _with_summary("notes on [[beta]] and [[gamma]]"),
        "bare": _with_summary("notes on [[delta]]"),  # delta has no frontmatter, so the export hides it
        "by-tag": _with_summary("notes on [[money]]"),
        "money": _with_summary("savings", "type: topic\ntags: [people]\n"),
    }) == {**{n: private for n in ("direct", "alias", "heading", "second", "bare", "by-tag")}, "money": []}


def test_lint_other_linked_summaries_keep_the_link_problem(tmp_path):
    link = ["summary contains a [[link]]"]
    pages = {
        "person": _with_summary("works with [[gamma]]", "type: person\ntags: [people]\n"),
        "to-public": _with_summary("see [[beta]]"),
        "to-missing": _with_summary("see [[ghost]]"),
        "to-infra": _with_summary("see [[TAGS]]"),
    }
    assert _summary_lint(tmp_path, pages) == {n: link for n in pages}


def test_lint_skips_summaries_of_script_written_pages(tmp_path):
    names = ("agent-todos", "pr-digest", "repos", "repos-private")
    log = "type: log\ntags: [ops, nosuchtag]\n"
    pages = {n: f"---\n{log}---\nbody\n" for n in names}
    assert _summary_lint(tmp_path / "missing", pages) == {n: ["unknown tag: nosuchtag"] for n in names}
    pages = {n: _with_summary("see [[gamma]]" + "x" * 300, log) for n in names}
    assert _summary_lint(tmp_path / "bad", pages) == {n: ["unknown tag: nosuchtag"] for n in names}


def test_linkedin_pages_not_orphans_or_linted(tmp_path):
    text = "---\ntype: log\ntags: [people, nosuchtag]\nupdated: 2026-10-01\n---\nSee [[missing-page]].\n"
    names = ("linkedin/performance", "linkedin/post-notes", "linkedin/other")
    build_wiki(tmp_path, unindexed={n: text for n in names})
    out = worklist.build(tmp_path, TODAY)
    assert [o for o in out["orphans"] if o.startswith("linkedin/")] == ["linkedin/other"]
    linted = [e for e in out["lint"] if e["page"].startswith("linkedin/")]
    assert {e["page"] for e in linted} == {"linkedin/other"}
    assert {"page": "linkedin/other", "problem": "broken link: [[missing-page]]"} in linted
    assert {"page": "linkedin/other", "problem": "unknown tag: nosuchtag"} in linted


def test_linkedin_pages_still_report_secrets(tmp_path):
    text = "---\ntype: log\ntags: [people]\nupdated: 2026-10-01\n---\npassword: hunter22x\n"
    build_wiki(tmp_path, unindexed={"linkedin/post-notes": text})
    assert {"page": "linkedin/post-notes", "problem": "secret pattern: password"} in worklist.build(
        tmp_path, TODAY)["lint"]
