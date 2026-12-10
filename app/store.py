import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import astuple, dataclass, fields
from datetime import datetime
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
    flagged: bool  # unusual, for the parent to look at: chore "other", or more than 5 points
    alexa_session_id: str


@dataclass
class CountedEntry:
    id: int
    at: datetime  # UTC
    kid: str
    chore: str
    detail: str
    points: float
    flagged: bool


COLUMNS = [field.name for field in fields(Entry)]


class EntryStore:
    def __init__(self, path: Path):
        self.path = path
        with self.connection() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, kid TEXT NOT NULL, "
                "chore TEXT NOT NULL, detail TEXT NOT NULL, level TEXT, points REAL NOT NULL, said_text TEXT NOT NULL, "
                "extraction_json TEXT NOT NULL, status TEXT NOT NULL, flagged INTEGER NOT NULL, "
                "alexa_session_id TEXT NOT NULL)"
            )

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as conn, conn:
            yield conn

    def add(self, entries: list[Entry]) -> list[int]:
        insert = f"INSERT INTO entries ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))}) RETURNING id"
        with self.connection() as conn:
            return [conn.execute(insert, astuple(entry)).fetchone()[0] for entry in entries]

    def counted(self) -> list[CountedEntry]:
        """Every entry that counts (status ok), oldest first: a few thousand rows a year, so standings read them all."""
        query = (
            "SELECT id, created_at, kid, chore, detail, points, flagged FROM entries WHERE status = 'ok' ORDER BY id"
        )
        with self.connection() as conn:
            rows = conn.execute(query).fetchall()
        return [
            CountedEntry(id, datetime.fromisoformat(at), kid, chore, detail, points, bool(flagged))
            for id, at, kid, chore, detail, points, flagged in rows
        ]

    def reject(self, entry_id: int) -> bool:
        """A parent's Reject: only an entry that counts can be rejected."""
        with self.connection() as conn:
            return (
                conn.execute(
                    "UPDATE entries SET status = 'rejected' WHERE id = ? AND status = 'ok'", (entry_id,)
                ).rowcount
                == 1
            )

    def mark_undone(self, ids: list[int]) -> None:
        with self.connection() as conn:
            conn.executemany("UPDATE entries SET status = 'undone' WHERE id = ?", [(entry_id,) for entry_id in ids])
