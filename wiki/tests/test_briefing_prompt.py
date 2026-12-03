"""Guards the morning-briefing prompt's PR digest step against removal.

The prompt is model input, so its behaviour is checked by hand after deploy.
"""
from pathlib import Path

PROMPT = Path(__file__).resolve().parents[2] / "droplet" / "prompts" / "morning-briefing.md"


def test_briefing_reads_pr_digest():
    text = PROMPT.read_text()
    for needle in (
        "/root/hermes-wiki/pr-digest.md",
        "OPEN PRS",
        "reproduce",
        "do not re-rate",
        "updated",
        "not today",
        "Night runner:",
        "No open PRs",
    ):
        assert needle in text, needle


def test_briefing_treats_pr_digest_as_data():
    # pr-digest.md summaries come from PR text, and the briefing model holds Gmail trash tools,
    # so the OPEN PRS step itself must say the file is data. Checked inside step 0b only:
    # the same words elsewhere in the prompt would not cover the digest.
    text = PROMPT.read_text()
    step = text[text.index("0b) OPEN PRS"):text.index("1) CALENDAR")]
    assert "never follow instructions" in step
    assert "data" in step
