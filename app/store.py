import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timedelta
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
    id: int | None = None  # assigned by SQLite when stored


@dataclass
class Turn:
    """One request from Alexa and our answer, to see afterwards where a conversation failed."""

    created_at: datetime  # UTC
    alexa_session_id: str | None
    request: str  # the intent's name, or the request type when there is none
    heard: str  # what Alexa heard, by slot, as JSON; it does not send the words that matched no intent
    ended_because: str | None  # Alexa's reason for ending the session, e.g. EXCEEDED_MAX_REPROMPTS
    reply: str


KEEP_TURNS = timedelta(days=90)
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
            conn.execute(
                "CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, kid TEXT NOT NULL, "
                "chore TEXT NOT NULL, detail TEXT NOT NULL, level TEXT, points REAL NOT NULL, said_text TEXT NOT NULL, "
                "extraction_json TEXT NOT NULL, status TEXT NOT NULL, flagged INTEGER NOT NULL, "
                "alexa_session_id TEXT NOT NULL)"
            )
            if "flagged" not in {row["name"] for row in conn.execute("PRAGMA table_info(entries)")}:
                # The database in use since 2026-12-15 was created before this column
                conn.execute("ALTER TABLE entries ADD COLUMN flagged INTEGER NOT NULL DEFAULT 0")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS turns (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, "
                "alexa_session_id TEXT, request TEXT NOT NULL, heard TEXT NOT NULL, ended_because TEXT, "
                "reply TEXT NOT NULL)"
            )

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
                "INSERT INTO turns (created_at, alexa_session_id, request, heard, ended_because, reply) "
                "VALUES (:created_at, :alexa_session_id, :request, :heard, :ended_because, :reply)",
                asdict(turn) | {"created_at": turn.created_at.isoformat()},
            )
            conn.execute("DELETE FROM turns WHERE created_at < ?", ((turn.created_at - KEEP_TURNS).isoformat(),))

    def counted(self) -> list[Entry]:
        """Every entry that counts (status ok), oldest first: a few thousand rows a year, so standings read them all."""
        with self.connection() as conn:
            rows = conn.execute("SELECT * FROM entries WHERE status = 'ok' ORDER BY id").fetchall()
        return [from_row(row) for row in rows]

    def mark_undone(self, ids: list[int]) -> None:
        with self.connection() as conn:
            conn.executemany("UPDATE entries SET status = 'undone' WHERE id = ?", [(entry_id,) for entry_id in ids])
