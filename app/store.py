import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime, timedelta
from pathlib import Path


@dataclass
class Entry:
    created_at: datetime  # UTC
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
    shared_by: int | None  # girls who did the chore together; None for entries recorded before Story 4c
    id: int | None = None  # assigned by SQLite when stored
    adjusted_at: str | None = None  # ISO 8601, UTC: when a parent last adjusted it (Story 4c)
    minutes: float | None = None  # how long it took her, if she said; only for reviewing the catalogue's points


@dataclass
class Turn:
    """One request from Alexa and our answer, to see afterwards where a conversation failed."""

    created_at: datetime  # UTC
    alexa_session_id: str | None
    request_type: str  # e.g. IntentRequest, LaunchRequest, SessionEndedRequest
    intent: str | None  # the intent's name, on IntentRequest
    heard: str  # what Alexa heard, by slot, as JSON; it does not send the words that matched no intent
    ended_because: str | None  # Alexa's reason for ending the session, e.g. EXCEEDED_MAX_REPROMPTS
    reply: str


KEEP_TURNS = timedelta(days=90)
# The schema, one change at a time and never edited once deployed: a database runs the ones after its user_version
MIGRATIONS = [
    # IF NOT EXISTS: the database in use since 2026-12-15 has this table from before migrations were counted
    (
        "CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, kid TEXT NOT NULL, "
        "chore TEXT NOT NULL, detail TEXT NOT NULL, level TEXT, points REAL NOT NULL, said_text TEXT NOT NULL, "
        "extraction_json TEXT NOT NULL, status TEXT NOT NULL, alexa_session_id TEXT NOT NULL)"
    ),
    "ALTER TABLE entries ADD COLUMN flagged INTEGER NOT NULL DEFAULT 0",
    (
        "CREATE TABLE turns (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, alexa_session_id TEXT, "
        "request_type TEXT NOT NULL, intent TEXT, heard TEXT NOT NULL, ended_because TEXT, reply TEXT NOT NULL)"
    ),
    "ALTER TABLE entries ADD COLUMN shared_by INTEGER",  # NULL for the entries before it: their share is unknown
    "ALTER TABLE entries ADD COLUMN adjusted_at TEXT",
    "ALTER TABLE entries ADD COLUMN minutes REAL",
]
COLUMNS = [field.name for field in fields(Entry)]


def to_row(entry: Entry) -> dict[str, object]:
    """SQLite keeps the time as ISO 8601 text."""
    return asdict(entry) | {"created_at": entry.created_at.isoformat()}


def from_row(row: sqlite3.Row) -> Entry:
    values = dict(row) | {"created_at": datetime.fromisoformat(row["created_at"]), "flagged": bool(row["flagged"])}
    return Entry(**values)


class EntryStore:
    def __init__(self, path: Path):
        self.path = path
        with self.connection() as conn:
            conn.execute("BEGIN")  # all the pending migrations and the new version, or none of them
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            for migration in MIGRATIONS[version:]:
                conn.execute(migration)
            conn.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn

    def add(self, entries: list[Entry]) -> list[int]:
        placeholders = ", ".join(f":{column}" for column in COLUMNS)
        insert = f"INSERT INTO entries ({', '.join(COLUMNS)}) VALUES ({placeholders}) RETURNING id"
        with self.connection() as conn:
            return [conn.execute(insert, to_row(entry)).fetchone()[0] for entry in entries]

    def add_turn(self, turn: Turn) -> None:
        """Also deletes the turns older than KEEP_TURNS."""
        with self.connection() as conn:
            conn.execute(
                "INSERT INTO turns (created_at, alexa_session_id, request_type, intent, heard, ended_because, reply) "
                "VALUES (:created_at, :alexa_session_id, :request_type, :intent, :heard, :ended_because, :reply)",
                asdict(turn) | {"created_at": turn.created_at.isoformat()},
            )
            conn.execute("DELETE FROM turns WHERE created_at < ?", ((turn.created_at - KEEP_TURNS).isoformat(),))

    def counted(self) -> list[Entry]:
        """Every entry that counts (status ok), oldest first: a few thousand rows a year, so standings read them all."""
        with self.connection() as conn:
            rows = conn.execute("SELECT * FROM entries WHERE status = 'ok' ORDER BY id").fetchall()
        return [from_row(row) for row in rows]

    def reject(self, entry_id: int) -> bool:
        """A parent's Reject: only an entry that counts can be rejected."""
        with self.connection() as conn:
            cursor = conn.execute("UPDATE entries SET status = 'rejected' WHERE id = ? AND status = 'ok'", (entry_id,))
            return cursor.rowcount == 1

    def counted_entry(self, entry_id: int) -> Entry | None:
        """Only an entry that counts can be adjusted, as only one can be rejected."""
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM entries WHERE id = ? AND status = 'ok'", (entry_id,)).fetchone()
        return from_row(row) if row else None

    def adjust(self, entry_id: int, level: str | None, points: float) -> bool:
        """False when the entry stopped counting since it was read (an undo or a Reject in between)."""
        with self.connection() as conn:
            cursor = conn.execute(
                "UPDATE entries SET level = ?, points = ?, adjusted_at = ? WHERE id = ? AND status = 'ok'",
                (level, points, datetime.now(UTC).isoformat(), entry_id),
            )
            return cursor.rowcount == 1

    def mark_undone(self, ids: list[int]) -> None:
        with self.connection() as conn:
            conn.executemany("UPDATE entries SET status = 'undone' WHERE id = ?", [(entry_id,) for entry_id in ids])
