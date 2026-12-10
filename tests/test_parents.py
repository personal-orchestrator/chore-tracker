"""The parent's side in the service (plan: Parents' side, Story 4b): unusual entries to Home Assistant, Reject."""

import asyncio
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app.parent_webhook import ParentWebhook
from tests.conftest import FakeLLM, add_entry, chore, stored

TOKEN = {"Authorization": "Bearer test-token"}


def test_an_unusual_entry_is_sent_to_home_assistant_after_the_answer(say, llm: FakeLLM, home_assistant):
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
    assert sent["at"].endswith("+01:00")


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


def test_home_assistant_down_is_logged_and_the_entry_kept(caplog):
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    webhook = ParentWebhook("http://home-assistant.test/hook", httpx.AsyncClient(transport=httpx.MockTransport(down)))
    webhook.queue({"id": 7})

    asyncio.run(webhook.send())

    assert "failed for entry 7: ConnectError" in caplog.text
    assert webhook.waiting == []


def test_reject_takes_an_entry_out_of_the_standings(client: TestClient, tracker, db_path: Path):
    add_entry(tracker.store, "Kasia", "table_set", 3)

    response = client.post("/entries/1/reject", headers=TOKEN)

    assert response.status_code == 204
    assert stored(db_path)[0]["status"] == "rejected"
    assert client.get("/standings", headers=TOKEN).json()["recent"] == []


def test_only_an_entry_that_counts_can_be_rejected(client: TestClient, tracker):
    add_entry(tracker.store, "Kasia", "table_set", 3, status="undone")

    assert client.post("/entries/1/reject", headers=TOKEN).status_code == 404
    assert client.post("/entries/99/reject", headers=TOKEN).status_code == 404


def test_reject_needs_the_bearer_token(client: TestClient, tracker):
    add_entry(tracker.store, "Kasia", "table_set", 3)

    assert client.post("/entries/1/reject").status_code == 401
    assert client.post("/entries/1/reject", headers={"Authorization": "Bearer wrong"}).status_code == 401
