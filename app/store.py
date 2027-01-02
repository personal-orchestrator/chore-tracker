import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import astuple, dataclass, fields
from datetime import UTC, datetime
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
    shared_by: int  # girls who did the chore together; NULL in the table for entries recorded before Story 4c


@dataclass
class CountedEntry:
    id: int
    at: datetime  # UTC
    kid: str
    chore: str
    detail: str
    points: float
    flagged: bool


@dataclass
class AdjustableEntry:
    chore: str
    level: str | None
    points: float
    shared_by: int | None


COLUMNS = [field.name for field in fields(Entry)]


class EntryStore:
    def __init__(self, path: Path):
        self.path = path
        with self.connection() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, kid TEXT NOT NULL, "
                "chore TEXT NOT NULL, detail TEXT NOT NULL, level TEXT, points REAL NOT NULL, said_text TEXT NOT NULL, "
                "extraction_json TEXT NOT NULL, status TEXT NOT NULL, flagged INTEGER NOT NULL, "
                "alexa_session_id TEXT NOT NULL, shared_by INTEGER, adjusted_at TEXT)"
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
            cursor = conn.execute("UPDATE entries SET status = 'rejected' WHERE id = ? AND status = 'ok'", (entry_id,))
            return cursor.rowcount == 1

    def adjustable(self, entry_id: int) -> AdjustableEntry | None:
        """Only an entry that counts can be adjusted, as only one can be rejected."""
        query = "SELECT chore, level, points, shared_by FROM entries WHERE id = ? AND status = 'ok'"
        with self.connection() as conn:
            row = conn.execute(query, (entry_id,)).fetchone()
        return AdjustableEntry(*row) if row else None

    def adjust(self, entry_id: int, level: str | None, points: float) -> None:
        with self.connection() as conn:
            conn.execute(
                "UPDATE entries SET level = ?, points = ?, adjusted_at = ? WHERE id = ? AND status = 'ok'",
                (level, points, datetime.now(UTC).isoformat(), entry_id),
            )

    def mark_undone(self, ids: list[int]) -> None:
        with self.connection() as conn:
            conn.executemany("UPDATE entries SET status = 'undone' WHERE id = ?", [(entry_id,) for entry_id in ids])
