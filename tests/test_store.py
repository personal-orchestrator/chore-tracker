import sqlite3
from contextlib import closing
from pathlib import Path

from app.store import EntryStore
from tests.conftest import add_entry


def test_a_database_from_before_flagged_keeps_its_entries_and_takes_new_ones(tmp_path: Path):
    old_db = tmp_path / "old.db"
    with closing(sqlite3.connect(old_db)) as conn, conn:
        conn.execute(
            "CREATE TABLE entries (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, kid TEXT NOT NULL, "
            "chore TEXT NOT NULL, detail TEXT NOT NULL, level TEXT, points REAL NOT NULL, said_text TEXT NOT NULL, "
            "extraction_json TEXT NOT NULL, status TEXT NOT NULL, alexa_session_id TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO entries VALUES (1, '2026-12-19T14:57:44+00:00', 'Zosia', 'meal', '', 'complex', 6, '', '{}', "
            "'ok', 's')"
        )

    EntryStore(old_db)
    store = EntryStore(old_db)  # and again on the next start
    add_entry(store, "Ania", "table_set", 1)

    assert [(e.kid, e.points, e.flagged) for e in store.counted()] == [("Zosia", 6, False), ("Ania", 1, False)]
