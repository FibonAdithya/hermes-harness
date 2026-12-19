import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from disk_cleanup import Config  # noqa: E402


@pytest.fixture
def cfg(tmp_path):
    return Config(
        home=tmp_path / "home",
        uid=1000,
        user="u",
        tmp=tmp_path / "tmp",
        docker="/x/docker",
        uv="/x/uv",
        hermes_wiki="/x/hermes-wiki",
        state_dir=tmp_path / "state",
    )


class FakeRun:
    """Stands in for subprocess.run; results keyed on argv joined with spaces (longest prefix wins)."""

    def __init__(self, results=None):
        self.results = results or {}
        self.calls = []

    def __call__(self, argv, **kwargs):
        if kwargs.get("capture_output") is not True:
            raise AssertionError(f"call lacks capture_output=True: {argv}")
        if kwargs.get("text") is not True:
            raise AssertionError(f"call lacks text=True: {argv}")
        if kwargs.get("timeout") is None:
            raise AssertionError(f"call lacks a timeout: {argv}")
        argv = list(argv)
        self.calls.append((argv, kwargs))
        line = " ".join(argv)
        best = None
        for key in self.results:
            if line.startswith(key) and (best is None or len(key) > len(best)):
                best = key
        if best is not None:
            return self.results[best]
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
