import json
import subprocess
from pathlib import Path

import pytest

import disk_cleanup as dc
from conftest import FakeRun


def cp(out="", code=0, err=""):
    return subprocess.CompletedProcess([], code, stdout=out, stderr=err)


def test_parse_docker_size():
    assert dc.parse_docker_size("2.66GB") == 2_660_000_000
    assert dc.parse_docker_size("26.68MB") == 26_680_000
    assert dc.parse_docker_size("119.6kB") == 119_600
    assert dc.parse_docker_size("0B") == 0
    assert dc.parse_docker_size("N/A") == 0


def test_docker_items(cfg):
    df = {
        "Images": [
            {"Containers": "1", "Repository": "actian/vectorai", "Tag": "latest", "Size": "2.66GB"},
            {"Containers": "0", "Repository": "<none>", "Tag": "<none>", "Size": "1GB"},
        ],
        "Containers": [],
        "Volumes": [
            {"Name": "unused", "Links": "0", "Size": "26.68MB"},
            {"Name": "used", "Links": "1", "Size": "5GB"},
        ],
        "BuildCache": [],
    }
    run = FakeRun({"/x/docker system df": cp(json.dumps(df))})
    items = dc.docker_items(cfg, run)
    assert [i.label for i in items] == ["actian/vectorai:latest", "volume unused"]
    assert items[0].size == 2_660_000_000
    assert "1 container" in items[0].hint
    assert items[1].hint == "docker volume rm unused"


def test_cargo_targets(tmp_path):
    (tmp_path / "a/target/x/target").mkdir(parents=True)
    (tmp_path / "a/target/CACHEDIR.TAG").write_text("x")
    (tmp_path / "a/target/x/target/CACHEDIR.TAG").write_text("x")
    (tmp_path / "b/target").mkdir(parents=True)
    items = dc.cargo_targets(tmp_path)
    assert [i.label for i in items] == [str(tmp_path / "a/target")]
    assert items[0].hint == f"cargo clean in {tmp_path / 'a'}"


def test_cargo_targets_in_hidden_dir(tmp_path):
    (tmp_path / ".fleet/w/target").mkdir(parents=True)
    (tmp_path / ".fleet/w/target/CACHEDIR.TAG").write_text("x")
    assert len(dc.cargo_targets(tmp_path)) == 1


def test_data_dirs_threshold(tmp_path):
    (tmp_path / "p/runs").mkdir(parents=True)
    (tmp_path / "p/runs/f").write_bytes(b"x" * 2048)
    (tmp_path / "p/data").mkdir()
    items = dc.data_dirs(tmp_path, min_size=1024)
    assert [i.label for i in items] == [str(tmp_path / "p/runs")]


def test_todo_text_limits():
    items = [
        dc.Item(f"n{i:02d}" + "x" * 400, (i + 1) * 10**9, "h" * 400) for i in range(25)
    ]
    title, details = dc.todo_text(12 * 1024**3, items, "2026-12-19")
    assert len(title) <= 120
    assert len(details) <= 15
    assert all(len(d) <= 300 for d in details)
    assert "n24" in details[1]
    assert "n14" not in "".join(details)


def put_state(cfg, id="0a1b2c"):
    cfg.state_dir.mkdir(parents=True)
    (cfg.state_dir / "todo-id").write_text(id)


def test_upsert_adds_when_no_state(cfg):
    run = FakeRun({"/x/hermes-wiki todo add": cp("0a1b2c\n")})
    out = dc.upsert_todo(cfg, run, "T", ["d1", "d2"])
    assert out == "added 0a1b2c"
    assert (cfg.state_dir / "todo-id").read_text().strip() == "0a1b2c"
    assert run.calls[0][0][:6] == ["/x/hermes-wiki", "todo", "add", "T", "--project", "hermes-harness"]
    assert run.calls[0][1]["timeout"] == 120


def test_upsert_edits_open_item(cfg):
    put_state(cfg)
    show = json.dumps({"id": "0a1b2c", "status": "open", "closed": None})
    run = FakeRun({"/x/hermes-wiki todo show": cp(show)})
    out = dc.upsert_todo(cfg, run, "T", ["d1", "d2"])
    assert out == "updated 0a1b2c"
    argvs = [c[0] for c in run.calls]
    edits = [a for a in argvs if a[2] == "edit"]
    assert len(edits) == 1 and "--clear-details" in edits[0]
    assert edits[0].count("--add-detail") == 2
    assert not [a for a in argvs if a[2] == "add"]


def test_upsert_adds_when_closed(cfg):
    put_state(cfg)
    show = json.dumps(
        {"id": "0a1b2c", "status": "done", "closed": {"at": "2026-12-20", "by": "owner", "reason": "done"}}
    )
    run = FakeRun({"/x/hermes-wiki todo show": cp(show), "/x/hermes-wiki todo add": cp("ffeedd\n")})
    assert dc.upsert_todo(cfg, run, "T", ["d"]) == "added ffeedd"
    assert (cfg.state_dir / "todo-id").read_text().strip() == "ffeedd"
    assert not [c for c in run.calls if c[0][2] == "edit"]


def test_upsert_adds_when_removed(cfg):
    put_state(cfg)
    run = FakeRun(
        {
            "/x/hermes-wiki todo show": cp("", 1, "hermes-wiki: no item with id 0a1b2c"),
            "/x/hermes-wiki todo add": cp("ffeedd\n"),
        }
    )
    assert dc.upsert_todo(cfg, run, "T", ["d"]) == "added ffeedd"
    assert [c for c in run.calls if c[0][2] == "add"]


def test_upsert_show_failure_other_than_missing_raises(cfg):
    put_state(cfg)
    run = FakeRun({"/x/hermes-wiki todo show": cp("", 1, "gh: HTTP 502")})
    with pytest.raises(RuntimeError, match="502"):
        dc.upsert_todo(cfg, run, "T", ["d"])
    assert not [c for c in run.calls if c[0][2] == "add"]


def test_upsert_state_write_failure_names_id(cfg, monkeypatch):
    def boom(self, *a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_text", boom)
    run = FakeRun({"/x/hermes-wiki todo add": cp("ffeedd\n")})
    with pytest.raises(RuntimeError, match="ffeedd"):
        dc.upsert_todo(cfg, run, "T", ["d"])


def test_todo_title_uses_threshold():
    title, _ = dc.todo_text(10 * 1024**3, [], "2026-12-19", threshold=50 * 1024**3)
    assert "below 50.0G" in title and "30" not in title
    assert len(title) <= 120


def test_report_dry_run_calls_no_wiki(cfg):
    import dataclasses

    c = dataclasses.replace(cfg, dry_run=True)
    c.home.mkdir(parents=True)
    run = FakeRun({"/x/docker info": cp("", 1)})
    assert dc.report_and_todo(c, run, 10 * 1024**3) == "would add or update todo"
    assert not any("todo" in a for argv, _ in run.calls for a in argv)


def test_report_survives_failing_docker_listing(cfg):
    t = cfg.home / "proj/target"
    t.mkdir(parents=True)
    (t / "CACHEDIR.TAG").write_text("x")
    run = FakeRun(
        {
            "/x/docker info": cp("", 0),
            "/x/docker system df": cp("", 1, "boom"),
            "/x/hermes-wiki todo add": cp("abc123\n"),
        }
    )
    out = dc.report_and_todo(cfg, run, 10 * 1024**3)
    assert out.startswith("added abc123")
    assert "docker" in out
    add = [a for a, _ in run.calls if a[:3] == ["/x/hermes-wiki", "todo", "add"]]
    assert len(add) == 1
    details = [add[0][i + 1] for i, a in enumerate(add[0]) if a == "--detail"]
    assert any(str(t) in d for d in details)
    assert any(d.startswith("docker listing failed:") for d in details)
    assert len(details) <= 15 and all(len(d) <= 300 for d in details)
    assert details[-1].startswith("Logs:")
