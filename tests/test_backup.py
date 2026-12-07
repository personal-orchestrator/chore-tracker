import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.backup import KEEP, backup
from app.store import EntryStore


def count_entries(path: Path) -> int:
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]


def test_a_backup_is_a_readable_copy_and_only_the_last_14_are_kept(tmp_path: Path):
    db_path = tmp_path / "chores.db"
    EntryStore(db_path)
    backup_dir = tmp_path / "backup"
    first_day = date(2026, 12, 1)

    for day in range(KEEP + 2):
        target = backup(db_path, backup_dir, first_day + timedelta(days=day))

    assert count_entries(target) == 0
    kept = sorted(path.name for path in backup_dir.iterdir())
    assert len(kept) == KEEP
    assert kept[0] == "chores-2026-12-03.db"


def test_a_second_backup_on_the_same_day_replaces_the_first(tmp_path: Path):
    db_path = tmp_path / "chores.db"
    EntryStore(db_path)

    backup(db_path, tmp_path / "backup", date(2026, 12, 7))
    backup(db_path, tmp_path / "backup", date(2026, 12, 7))

    assert [path.name for path in (tmp_path / "backup").iterdir()] == ["chores-2026-12-07.db"]


def test_a_missing_database_fails_instead_of_backing_up_an_empty_one(tmp_path: Path):
    with pytest.raises(sqlite3.OperationalError):
        backup(tmp_path / "missing.db", tmp_path / "backup", date(2026, 12, 7))

    assert not (tmp_path / "missing.db").exists()


def test_a_path_with_uri_characters_is_backed_up_read_only(tmp_path: Path):
    db_path = tmp_path / "a#b?c%" / "chores.db"
    db_path.parent.mkdir()
    EntryStore(db_path)

    target = backup(db_path, tmp_path / "backup", date(2026, 12, 7))

    assert count_entries(target) == 0  # the table exists: the real database was copied
    assert not (tmp_path / "a").exists()  # the path, cut at "#", would have created an empty database here
