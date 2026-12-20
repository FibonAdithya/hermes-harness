import os
from pathlib import Path

import pytest

import disk_cleanup
from disk_cleanup import Skip, clean_stale, remove_entry, stale_entries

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


def test_dir_symlink_inside_stale_folder_not_followed(tmp_path):
    root = tmp_path / "root"
    old = root / "old"
    old.mkdir(parents=True)
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    target = outside / "f"
    target.write_text("keep")
    link = old / "dirlink"
    link.symlink_to(outside, target_is_directory=True)
    age(target, 0)
    age(outside, 0)
    age(link, 30)
    age(old, 30)
    assert stale_entries(root, NOW, 7) == [old]
    clean_stale(root, NOW, 7, dry_run=False)
    assert not old.exists()
    assert target.read_text() == "keep"


def test_top_level_symlink_to_fresh_dir_is_stale_and_target_survives(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "fresh"
    outside.mkdir()
    target = outside / "f"
    target.write_text("keep")
    link = root / "link"
    link.symlink_to(outside, target_is_directory=True)
    age(target, 0)
    age(outside, 0)
    age(link, 30)
    assert stale_entries(root, NOW, 7) == [link]
    assert clean_stale(root, NOW, 7, dry_run=False) == "removed 1"
    assert not link.is_symlink()
    assert target.read_text() == "keep"


def test_failed_removal_removes_the_rest_and_raises(tmp_path, monkeypatch):
    root = tmp_path / "root"
    for n in ("a_bad", "b_good"):
        (root / n).mkdir(parents=True)
        age(root / n, 30)
    real = disk_cleanup.remove_entry

    def fake(p):
        if p.name == "a_bad":
            raise OSError("denied")
        real(p)

    monkeypatch.setattr(disk_cleanup, "remove_entry", fake)
    with pytest.raises(RuntimeError, match="a_bad"):
        clean_stale(root, NOW, 7, dry_run=False)
    assert (root / "a_bad").exists()
    assert not (root / "b_good").exists()


def test_remove_entry_file_and_symlink(tmp_path):
    f = tmp_path / "f"
    f.write_text("x")
    remove_entry(f)
    assert not f.exists()
    target = tmp_path / "t"
    target.mkdir()
    (target / "x").write_text("keep")
    link = tmp_path / "l"
    link.symlink_to(target, target_is_directory=True)
    remove_entry(link)
    assert not link.is_symlink()
    assert (target / "x").exists()


def test_entry_with_other_device_is_never_stale(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "a" / "m").mkdir(parents=True)
    (root / "a" / "m" / "f").write_text("x")
    age(root / "a" / "m" / "f", 30)
    age(root / "a" / "m", 30)
    age(root / "a", 30)
    real = disk_cleanup._dev
    monkeypatch.setattr(
        disk_cleanup, "_dev", lambda p: real(p) + 1 if Path(p).name == "m" else real(p)
    )
    assert stale_entries(root, NOW, 7) == []
    assert clean_stale(root, NOW, 7, False) == "removed 0"
    assert (root / "a" / "m" / "f").exists()


def test_entry_that_is_a_mount_point_is_never_stale(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "m").mkdir(parents=True)
    (root / "m" / "f").write_text("x")
    age(root / "m" / "f", 30)
    age(root / "m", 30)
    real = disk_cleanup._dev
    monkeypatch.setattr(
        disk_cleanup, "_dev",
        lambda p: real(p) + 1 if Path(p).name == "m" or Path(p).parent.name == "m" else real(p),
    )
    assert stale_entries(root, NOW, 7) == []
    assert clean_stale(root, NOW, 7, False) == "removed 0"
    assert (root / "m" / "f").exists()


def test_vanished_entry_is_not_a_failure(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "a").mkdir(parents=True)
    age(root / "a", 30)

    def gone(p):
        raise FileNotFoundError(p)

    monkeypatch.setattr(disk_cleanup, "remove_entry", gone)
    assert clean_stale(root, NOW, 7, False) == "removed 1"
