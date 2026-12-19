import os
from pathlib import Path

import pytest

from disk_cleanup import Skip, clean_stale, stale_entries

NOW = 1_800_000_000.0
DAY = 86400


def age(p: Path, days: float) -> None:
    t = NOW - days * DAY
    os.utime(p, (t, t), follow_symlinks=False)


def test_old_folder_is_stale(tmp_path):
    root = tmp_path / "root"
    (root / "a").mkdir(parents=True)
    f = root / "a" / "f.txt"
    f.write_text("x")
    age(f, 8)
    age(root / "a", 8)
    assert stale_entries(root, NOW, 7) == [root / "a"]


def test_deep_new_file_keeps_folder(tmp_path):
    root = tmp_path / "root"
    deep = root / "a" / "b"
    deep.mkdir(parents=True)
    f = deep / "c.txt"
    f.write_text("x")
    age(f, 1)
    age(deep, 30)
    age(root / "a", 30)
    assert stale_entries(root, NOW, 7) == []


def test_six_days_is_not_stale(tmp_path):
    root = tmp_path / "root"
    (root / "a").mkdir(parents=True)
    f = root / "a" / "f.txt"
    f.write_text("x")
    age(f, 6)
    age(root / "a", 6)
    assert stale_entries(root, NOW, 7) == []


def test_exactly_seven_days_is_not_stale(tmp_path):
    root = tmp_path / "root"
    (root / "a").mkdir(parents=True)
    f = root / "a" / "f.txt"
    f.write_text("x")
    age(f, 7)
    age(root / "a", 7)
    assert stale_entries(root, NOW, 7) == []


def test_symlink_not_followed(tmp_path):
    root = tmp_path / "root"
    old = root / "old"
    old.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "f"
    target.write_text("keep")
    link = old / "link"
    link.symlink_to(target)
    age(target, 0)
    age(link, 30)
    age(old, 30)
    assert stale_entries(root, NOW, 7) == [old]
    assert clean_stale(root, NOW, 7, dry_run=False) == "removed 1"
    assert not old.exists()
    assert target.read_text() == "keep"


def test_missing_root_skips(tmp_path):
    with pytest.raises(Skip):
        clean_stale(tmp_path / "nope", NOW, 7, dry_run=False)


def test_dry_run_deletes_nothing(tmp_path):
    root = tmp_path / "root"
    (root / "stale1").mkdir(parents=True)
    age(root / "stale1", 30)
    note = clean_stale(root, NOW, 7, dry_run=True)
    assert note == "would remove 1: stale1"
    assert (root / "stale1").exists()


def test_clean_removes_only_stale(tmp_path):
    root = tmp_path / "root"
    (root / "old").mkdir(parents=True)
    (root / "new").mkdir()
    age(root / "old", 30)
    age(root / "new", 1)
    assert clean_stale(root, NOW, 7, dry_run=False) == "removed 1"
    assert not (root / "old").exists()
    assert (root / "new").exists()
