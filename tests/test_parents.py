"""The parent's side in the service (plan: Parents' side, Story 4b): unusual entries to Home Assistant, Reject."""

from datetime import datetime
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app.parent_webhook import ParentWebhook
from app.standings import TIMEZONE
from tests.conftest import BEARER, HA_WEBHOOK_URL, FakeLLM, add_entry, chore, stored


def speech(response: dict) -> str:
    return response["outputSpeech"]["text"]


def test_an_unusual_entry_is_sent_to_home_assistant(say, llm: FakeLLM, home_assistant):
    llm.reply(chore(["Girl A"], "meal", "pasta with a sauce", 3), chore(["Girl A"], "table_set"))

    say("Zosia made pasta with a sauce and set the table")

    [sent] = home_assistant  # the table is not unusual
    assert {key: sent[key] for key in ("kid", "chore", "level", "points", "detail", "status")} == {
        "kid": "Zosia",
        "chore": "Prepare breakfast or supper",
        "level": "complex",
        "points": 6,
        "detail": "pasta with a sauce",
        "status": "ok",
    }
    assert set(sent) == {"id", "kid", "chore", "level", "points", "detail", "status", "at"}
    assert datetime.fromisoformat(sent["at"]).utcoffset() == datetime.now(TIMEZONE).utcoffset()  # Warsaw time


def test_thats_wrong_sends_the_unusual_entry_again_as_undone(say, llm: FakeLLM, home_assistant):
    llm.reply(chore(["Girl A"], "other", "washed the car", 2))
    say("Zosia washed the car")

    say(intent="UndoIntent")

    assert [(e["id"], e["status"]) for e in home_assistant] == [(1, "ok"), (1, "undone")]


def test_ordinary_entries_are_not_sent(say, llm: FakeLLM, home_assistant):
    llm.reply(chore(["Girl A"], "table_set"))
    say("Zosia set the table")
    say(intent="UndoIntent")

    assert home_assistant == []


def test_home_assistant_down_is_logged_and_the_entry_kept(say, llm: FakeLLM, tracker, db_path: Path, caplog):
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    tracker.webhook = ParentWebhook(HA_WEBHOOK_URL, httpx.AsyncClient(transport=httpx.MockTransport(down)))
    llm.reply(chore(["Girl A"], "other", "washed the car", 2))

    response = say("Zosia washed the car")

    assert speech(response).startswith("Got it. Zosia")
    assert "failed for entry 1: ConnectError" in caplog.text
    assert [e["status"] for e in stored(db_path)] == ["ok"]


def test_reject_takes_an_entry_out_of_the_standings(client: TestClient, tracker, db_path: Path):
    add_entry(tracker.store, "Kasia", "table_set", 3)

    response = client.post("/entries/1/reject", headers=BEARER)

    assert response.status_code == 204
    assert stored(db_path)[0]["status"] == "rejected"
    assert client.get("/standings", headers=BEARER).json()["recent"] == []


def test_only_an_entry_that_counts_can_be_rejected(client: TestClient, tracker):
    add_entry(tracker.store, "Kasia", "table_set", 3, status="undone")

    assert client.post("/entries/1/reject", headers=BEARER).status_code == 404
    assert client.post("/entries/99/reject", headers=BEARER).status_code == 404


def test_reject_needs_the_bearer_token(client: TestClient, tracker):
    add_entry(tracker.store, "Kasia", "table_set", 3)

    assert client.post("/entries/1/reject").status_code == 401
    assert client.post("/entries/1/reject", headers={"Authorization": "Bearer wrong"}).status_code == 401
