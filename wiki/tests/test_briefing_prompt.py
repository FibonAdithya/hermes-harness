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
