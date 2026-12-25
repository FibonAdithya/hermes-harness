"""Parse linkedin/post-notes.md: one section per post with its topic, hook, draft and posted text."""
import re
from dataclasses import dataclass

TOPICS = ("benchmarks", "legibility", "autoresearch", "investing", "self-improving", "maths", "career", "other")
HOOKS = ("claim", "question", "story", "result", "announcement", "other")

_SECTION = re.compile(r"^## (\d{10,})\s*$", re.M)
_TEXT = re.compile(r"^### Text[ \t]*$", re.M)
_FIELD = re.compile(r"^- (url|topic|hook|draft):[ \t]*(.*?)[ \t\r]*$", re.M)
_LINK = re.compile(r"\[\[([^\]|#]+)")


@dataclass(frozen=True)
class Note:
    id: str
    url: str
    topic: str
    hook: str
    draft: str | None
    text: str | None


def _parse_section(pid: str, body: str) -> Note | str:
    """The note, or what is wrong with the section."""
    fields, text = body, ""
    m = _TEXT.search(body)
    if m:
        fields, text = body[:m.start()], body[m.end():]
    values = dict(_FIELD.findall(fields))
    for name, allowed in (("topic", TOPICS), ("hook", HOOKS)):
        value = values.get(name, "")
        if not value:
            return f"no {name}"
        if value not in allowed:
            return f"unknown {name} {value!r}"
    draft = _LINK.search(values.get("draft", ""))
    return Note(pid, values.get("url", ""), values["topic"], values["hook"],
                draft.group(1).strip() if draft else None, text.strip() or None)


def parse_notes(text: str) -> tuple[dict[str, Note], dict[str, str]]:
    """Notes by post ID and problems by post ID; an ID is in only one of the two."""
    notes: dict[str, Note] = {}
    problems: dict[str, str] = {}
    heads = list(_SECTION.finditer(text))
    for m, following in zip(heads, [*heads[1:], None]):
        pid = m.group(1)
        if pid in notes or pid in problems:
            notes.pop(pid, None)
            problems[pid] = "two sections for this post"
            continue
        result = _parse_section(pid, text[m.end():following.start() if following else len(text)])
        if isinstance(result, Note):
            notes[pid] = result
        else:
            problems[pid] = result
    return notes, problems
