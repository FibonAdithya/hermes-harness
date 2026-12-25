import pytest

from hermes_wiki.linkedin_notes import Note, parse_notes

ID, ID2 = "7000000000000000001", "7000000000000000002"
FRONT = "---\ntype: log\ntags: [writing, people]\n---\nIntro line.\n\n"


def section(pid=ID, topic="- topic: maths\n", hook="- hook: claim\n", text="### Text\nHello\n"):
    return f"## {pid}\n- url: https://x/{pid}\n{topic}{hook}- draft: [[files/some-draft|Draft]]\n\n{text}\n"


def test_full_section():
    notes, problems = parse_notes(FRONT + section())
    assert notes == {ID: Note(ID, f"https://x/{ID}", "maths", "claim", "files/some-draft", "Hello")}
    assert problems == {}


def test_optional_fields():
    notes, _ = parse_notes(f"## {ID}  \n- topic: other\n- hook: other\n### Text\n\n")
    assert notes == {ID: Note(ID, "", "other", "other", None, None)}


def test_text_keeps_its_own_headings():
    text = "Intro\n\n## My heading\n\n- topic: cooking\n\n### Text\n\nEnd"
    notes, _ = parse_notes(section(text=f"### Text\n{text}\n"))
    assert notes[ID].text == text
    assert notes[ID].topic == "maths"


def test_two_sections_do_not_bleed():
    notes, _ = parse_notes(section() + section(ID2, text="### Text\nSecond\n"))
    assert notes[ID].text == "Hello"
    assert notes[ID2].text == "Second"


@pytest.mark.parametrize("text, problem", [
    (section(topic="- topic: cooking\n"), "unknown topic 'cooking'"),
    (section(hook="- hook: shout\n"), "unknown hook 'shout'"),
    (section(topic=""), "no topic"),
    (section(hook=""), "no hook"),
    (section() + section(), "two sections for this post"),
])
def test_problems(text, problem):
    assert parse_notes(text) == ({}, {ID: problem})


def test_bad_section_does_not_hide_a_good_one():
    notes, problems = parse_notes(section(hook="") + section(ID2))
    assert list(notes) == [ID2]
    assert list(problems) == [ID]


def test_empty_file():
    assert parse_notes("") == ({}, {})
