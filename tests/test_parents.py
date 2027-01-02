"""The parent's side in the service (plan: Parents' side, Story 4b): unusual entries to Home Assistant, Reject."""

import sqlite3
from contextlib import closing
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


def adjust(client: TestClient, entry_id: int, body: dict) -> int:
    return client.post(f"/entries/{entry_id}/adjust", headers=BEARER, json=body).status_code


def recent_points(client: TestClient) -> dict[str, float]:
    return {e["kid"]: e["points"] for e in client.get("/standings", headers=BEARER).json()["recent"]}


def test_a_shared_chore_records_how_many_girls_shared_it(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl B", "Girl C"], "shopping_unpack", level=1))
    llm.reply(chore(["Girl A"], "table_set"))
    llm.reply(chore([], "table_set"))
    llm.reply(chore(["Girl C"], "shopping_unpack", speaker=True))
    say("Ania and Kasia unpacked the shopping")
    say("Zosia set the table")
    say("I set the table")
    say(kid="Zosia")

    say("I and Kasia unpacked the shopping")

    assert [(e["kid"], e["shared_by"]) for e in stored(db_path)] == [
        ("Ania", 2),
        ("Kasia", 2),
        ("Zosia", 1),
        ("Zosia", 1),
        ("Kasia", 2),
        ("Zosia", 2),
    ]


def test_a_new_level_scores_from_the_catalogue_now_split_as_recorded(
    say, llm: FakeLLM, client: TestClient, tracker, db_path: Path
):
    llm.reply(chore(["Girl B", "Girl C"], "shopping_unpack", level=1))
    say("Ania and Kasia unpacked the shopping")
    tracker.catalogue.find("shopping_unpack").levels[0].points = 4  # normal, the level it was recorded at, retuned

    assert adjust(client, 1, {"level": "big"}) == 204

    assert recent_points(client) == {"Ania": 2.5, "Kasia": 1}  # big 5 / 2; scaling 1 by 5/4 would give 1.2
    ania, kasia = stored(db_path)
    assert (ania["level"], ania["adjusted_at"] is not None) == ("big", True)
    assert kasia["adjusted_at"] is None


def test_a_null_points_key_is_a_level_change(client: TestClient, tracker):
    add_entry(tracker.store, "Kasia", "shopping_unpack", 1)

    assert adjust(client, 1, {"level": "big", "points": None}) == 204
    assert recent_points(client) == {"Kasia": 5}


def test_points_set_by_a_parent_are_rounded_and_clear_the_level(
    say, llm: FakeLLM, client: TestClient, db_path: Path, caplog
):
    llm.reply(chore(["Girl A"], "meal", "scrambled eggs", 2))
    say("Zosia made scrambled eggs for everyone")

    assert adjust(client, 1, {"points": 2.56}) == 204

    [entry] = stored(db_path)
    assert (entry["points"], entry["level"], entry["status"]) == (2.6, None, "ok")
    assert "Entry 1 adjusted from medium 3.0 to None 2.6" in caplog.text


def test_an_adjustment_that_cannot_apply_gets_422_and_changes_nothing(client: TestClient, tracker, db_path: Path):
    add_entry(tracker.store, "Kasia", "table_set", 1)  # no levels
    add_entry(tracker.store, "Kasia", "shopping_unpack", 1)
    add_entry(tracker.store, "Kasia", "shopping_unpack", 1)  # recorded before Story 4c, below
    add_entry(tracker.store, "Kasia", "gone_from_the_catalogue", 1)
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute("UPDATE entries SET shared_by = NULL WHERE id = 3")
    before = stored(db_path)

    assert adjust(client, 1, {"level": "small"}) == 422
    assert adjust(client, 2, {"level": "huge"}) == 422
    assert adjust(client, 3, {"level": "big"}) == 422
    assert adjust(client, 4, {"level": "quick"}) == 422  # a level of "other", which it must not fall back to
    assert adjust(client, 2, {"level": "big", "points": 2}) == 422
    assert adjust(client, 2, {}) == 422
    assert adjust(client, 2, {"points": 10.04}) == 422
    assert adjust(client, 2, {"points": -1}) == 422
    assert stored(db_path) == before
    assert adjust(client, 3, {"points": 2}) == 204  # points still fix an entry recorded before Story 4c


def test_only_an_entry_that_counts_can_be_adjusted(client: TestClient, tracker):
    add_entry(tracker.store, "Kasia", "table_set", 1, status="undone")
    add_entry(tracker.store, "Kasia", "table_set", 1, status="rejected")

    assert adjust(client, 1, {"points": 2}) == 404
    assert adjust(client, 2, {"points": 2}) == 404
    assert adjust(client, 99, {"points": 2}) == 404


def test_an_entry_rejected_while_being_adjusted_is_not_reported_adjusted(
    client: TestClient, tracker, db_path: Path, monkeypatch, caplog
):
    add_entry(tracker.store, "Kasia", "table_set", 1)
    read = tracker.store.counted_entry

    def read_then_rejected(entry_id: int):
        entry = read(entry_id)
        tracker.store.reject(entry_id)  # the parent's other tap, or her "that's wrong", lands in between
        return entry

    monkeypatch.setattr(tracker.store, "counted_entry", read_then_rejected)

    assert adjust(client, 1, {"points": 5}) == 404
    assert [(e["status"], e["points"], e["adjusted_at"]) for e in stored(db_path)] == [("rejected", 1, None)]
    assert "adjusted" not in caplog.text


def test_adjust_needs_the_bearer_token(client: TestClient, tracker):
    add_entry(tracker.store, "Kasia", "table_set", 1)

    response = client.post("/entries/1/adjust", headers={"Authorization": "Bearer wrong"}, json={"points": 2})

    assert response.status_code == 401


def test_adjusting_a_flagged_entry_sends_nothing(say, llm: FakeLLM, client: TestClient, tracker, home_assistant):
    llm.reply(chore(["Girl A"], "other", "washed the car", 2))
    say("Zosia washed the car")
    sent = list(home_assistant)

    assert adjust(client, 1, {"points": 8}) == 204

    assert home_assistant == sent
    assert tracker.webhook.waiting == []
