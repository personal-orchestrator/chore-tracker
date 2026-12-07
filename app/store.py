import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import astuple, dataclass, fields
from pathlib import Path


@dataclass
class Entry:
    created_at: str  # ISO 8601, UTC
    kid: str
    chore: str
    detail: str
    level: str | None  # the level's name, for chores with levels
    points: float
    said_text: str
    extraction_json: str
    status: str  # ok | rejected | undone | self
    alexa_session_id: str


COLUMNS = [field.name for field in fields(Entry)]


class EntryStore:
    def __init__(self, path: Path):
        self.path = path
        with self.connection() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, kid TEXT NOT NULL, "
                "chore TEXT NOT NULL, detail TEXT NOT NULL, level TEXT, points REAL NOT NULL, said_text TEXT NOT NULL, "
                "extraction_json TEXT NOT NULL, status TEXT NOT NULL, alexa_session_id TEXT NOT NULL)"
            )

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as conn, conn:
            yield conn

    def add(self, entries: list[Entry]) -> list[int]:
        insert = f"INSERT INTO entries ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))}) RETURNING id"
        with self.connection() as conn:
            return [conn.execute(insert, astuple(entry)).fetchone()[0] for entry in entries]

    def mark_undone(self, ids: list[int]) -> None:
        with self.connection() as conn:
            conn.executemany("UPDATE entries SET status = 'undone' WHERE id = ?", [(entry_id,) for entry_id in ids])
