import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.store import EntryStore, Turn
from tests.conftest import FakeLLM, add_entry, alexa_body, chore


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


def turns(db_path: Path) -> list[tuple[str, str | None, str, str | None, str]]:
    with closing(sqlite3.connect(db_path)) as conn:
        return conn.execute("SELECT request_type, intent, heard, ended_because, reply FROM turns ORDER BY id").fetchall()


def test_every_turn_is_kept_with_what_alexa_heard_and_our_reply(client, say, llm: FakeLLM, db_path: Path):
    llm.reply(chore([], "table_set"))
    say("set the table")
    say(kid="Kasha", kid_resolved_to="Kasia")
    not_understood = say(intent="AMAZON.FallbackIntent")
    ended = json.loads(alexa_body(intent=None))
    ended["request"] |= {"type": "SessionEndedRequest", "reason": "EXCEEDED_MAX_REPROMPTS"}
    client.post("/alexa", json=ended)

    report, name, fallback, end = turns(db_path)
    assert report == ("IntentRequest", "ReportIntent", '{"report": "set the table"}', None, "What's your name?")
    assert name[:3] == ("IntentRequest", "ReportIntent", '{"kid": "Kasha"}')  # as heard, not as resolved
    assert fallback == ("IntentRequest", "AMAZON.FallbackIntent", "{}", None, not_understood["outputSpeech"]["text"])
    assert end == ("SessionEndedRequest", None, "{}", "EXCEEDED_MAX_REPROMPTS", "")


def test_turns_older_than_90_days_are_deleted(db_path: Path):
    store = EntryStore(db_path)
    now = datetime.now(UTC)
    for days in (91, 89, 0):
        store.add_turn(Turn(now - timedelta(days=days), "s", "IntentRequest", None, "{}", None, reply=f"{days} days ago"))

    assert [turn[4] for turn in turns(db_path)] == ["89 days ago", "0 days ago"]
