"""The Echo Show's screen through /alexa (plan: Summary on the Echo Show). How it looks is checked on the real Show."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.standings import TIMEZONE
from app.standings_screen import render
from app.standings_speech import next_up
from app.store import Entry, EntryStore
from tests.conftest import FakeLLM, chore, stored


def add(db_path: Path, kid: str, chore_id: str, points: float) -> None:
    entry = Entry(datetime.now(UTC).isoformat(), kid, chore_id, "", None, points, "", "{}", "ok", False, "s")
    EntryStore(db_path).add([entry])


def screen(response: dict[str, Any]) -> dict[str, Any]:
    [directive] = response["directives"]
    assert directive["type"] == "Alexa.Presentation.APL.RenderDocument"
    assert directive["document"]["mainTemplate"]["parameters"] == ["standings"]
    return directive["datasources"]["standings"]


def test_opening_the_skill_on_a_show_renders_the_standings(say, db_path: Path, tracker):
    add(db_path, "Kasia", "table_set", 3)

    data = screen(say(intent=None, screen=True))

    labels = [bar["label"] for bar in data["bars"]]
    assert len(labels) == 4  # three girls, oldest first, and the family's month
    assert any(label.startswith("Kasia: 3") for label in labels)
    assert labels[-1].startswith("Family, ")
    assert data["entries"] == [{"text": "Kasia: Set the table, 3 points", "highlighted": False}]
    assert data["next"] == next_up(tracker.standings(datetime.now(UTC)))  # the same sentence Alexa says


def test_a_device_without_a_screen_gets_speech_only(say):
    assert "directives" not in say(intent=None)


def test_after_a_report_its_entries_are_highlighted(say, llm: FakeLLM, db_path: Path):
    add(db_path, "Zosia", "table_set", 1)
    llm.reply(chore(["Girl C"], "dishwasher_unload"))

    data = screen(say("Kasia unloaded the dishwasher", screen=True))

    assert data["entries"] == [
        {"text": "Kasia: Unload the dishwasher, 2 points", "highlighted": True},
        {"text": "Zosia: Set the table, 1 point", "highlighted": False},
    ]


def test_a_question_is_asked_without_the_screen(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore([], "table_set"))

    response = say("I set the table", screen=True)

    assert [d["type"] for d in response["directives"]] == ["Dialog.ElicitSlot"]
    assert stored(db_path) == []


def test_the_verdict_lines_and_bars_at_a_fixed_time(tracker, db_path: Path):
    for kid, points, day in (("Zosia", 40, 15), ("Ania", 12, 16), ("Kasia", 20, 31)):
        when = datetime(2026, 12, day, 12, tzinfo=TIMEZONE)
        EntryStore(db_path).add(
            [Entry(when.astimezone(UTC).isoformat(), kid, "meal", "", None, points, "", "{}", "ok", False, "s")]
        )

    december = render(tracker.standings(datetime(2026, 12, 20, 19, tzinfo=TIMEZONE)), [])["datasources"]["standings"]
    january = render(tracker.standings(datetime(2027, 1, 3, 19, tzinfo=TIMEZONE)), [])["datasources"]["standings"]

    assert december["verdicts"] == ["Last week: Zosia 40 of 40 ✓  Ania 12 of 30  Kasia 0 of 20"]
    assert december["bars"][0] == {"label": "Zosia: 0 of 40", "percent": 0, "reached": False}
    assert december["bars"][-1] == {"label": "Family, December: 72 points", "percent": None, "reached": False}
    assert january["bars"][-1]["label"] == "Family, January: 0 of 300"
