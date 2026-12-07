"""Reports through /alexa, with the LLM faked behind the real prompt and parser (plan: The gate)."""

from pathlib import Path

import pytest

from app import extraction
from tests.conftest import KIDS, FakeLLM, chore, stored

ANYTHING_ELSE = "Anything else? Or say 'that's wrong'."


def speech(response) -> str:
    return response["outputSpeech"]["text"]


def elicited_slot(response) -> str | None:
    directives = response.get("directives", [])
    return directives[0]["slotToElicit"] if directives else None


def test_a_meal_is_stored_with_its_level_and_points_and_the_session_stays_open(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl A"], "meal", "scrambled eggs", 2))

    response = say("Zosia made scrambled eggs for everyone")

    [entry] = stored(db_path)
    assert (entry["kid"], entry["chore"], entry["level"], entry["points"]) == ("Zosia", "meal", "medium", 4)
    assert entry["status"] == "ok"
    assert entry["said_text"] == "Zosia made scrambled eggs for everyone"
    assert (
        speech(response)
        == f"Got it. Zosia: Prepare breakfast or supper, scrambled eggs, medium, 4 points. {ANYTHING_ELSE}"
    )
    assert response["shouldEndSession"] is False
    assert response["reprompt"]["outputSpeech"]["text"] == ANYTHING_ELSE


def test_a_chore_done_together_is_split(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl B", "Girl C"], "dishwasher_unload"))

    say("Ania and Kasia unloaded the dishwasher")

    assert [(e["kid"], e["chore"], e["points"]) for e in stored(db_path)] == [
        ("Ania", "dishwasher_unload", 1),
        ("Kasia", "dishwasher_unload", 1),
    ]


def test_points_split_three_ways_keep_one_decimal(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl A", "Girl B", "Girl C"], "dishwasher_unload"))

    say("Zosia, Ania and Kasia unloaded the dishwasher")

    assert [e["points"] for e in stored(db_path)] == [0.7, 0.7, 0.7]


def test_the_llm_never_sees_a_name_and_the_entry_carries_the_real_girl(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl A"], "pet_or_plants"), chore(["Girl B"], "table_set"))

    say("ZOSIENKA fed the cat and anya set the table, Sosia said")

    sent = llm.prompts[0]
    assert "Girl A fed the cat and Girl B set the table, Girl A said" in sent
    spoken_names = [spoken for kid in KIDS for spoken in [kid.name, *kid.aliases]]
    assert not [name for name in spoken_names if name.lower() in sent.lower()]
    assert [e["kid"] for e in stored(db_path)] == ["Zosia", "Ania"]


def test_a_meal_without_detail_asks_what_she_made_and_scores_the_answer_with_a_second_call(
    say, llm: FakeLLM, db_path: Path
):
    llm.reply(chore(["Girl A"], "meal"))
    llm.reply(chore(["Girl A"], "meal", "pancakes from scratch", 3))

    question = say("Zosia made breakfast")
    assert stored(db_path) == []
    response = say("pancakes from scratch")

    assert speech(question) == "What did you make?"
    assert elicited_slot(question) == "report"
    second_prompt = llm.prompts[1]
    assert 'Girl A made breakfast\nAsked "What did you make?", she answered: pancakes from scratch' in second_prompt
    assert "Zosia" not in second_prompt
    [entry] = stored(db_path)
    assert (entry["kid"], entry["level"], entry["points"]) == ("Zosia", "complex", 6)
    assert speech(response).startswith("Got it. Zosia: Prepare breakfast or supper, pancakes from scratch")


def test_a_detail_still_unclear_after_the_question_is_level_1(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl A"], "meal_cleanup"))
    llm.reply(chore(["Girl A"], "meal_cleanup"))

    assert speech(say("Zosia cleaned up")) == "Cleaning up after what?"
    say("I don't know")

    [entry] = stored(db_path)
    assert (entry["level"], entry["points"]) == ("light", 2)


def test_no_name_asks_who_did_it_and_the_answer_completes_the_entry_without_another_llm_call(
    say, llm: FakeLLM, db_path: Path
):
    llm.reply(chore([], "dishwasher_unload"))

    question = say("I unloaded the dishwasher")
    say(kid="Kasha")

    assert speech(question) == "Who did that?"
    assert elicited_slot(question) == "kid"
    assert len(llm.prompts) == 1
    assert [(e["kid"], e["chore"]) for e in stored(db_path)] == [("Kasia", "dishwasher_unload")]


def test_the_name_is_asked_before_the_detail(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore([], "meal"))
    llm.reply(chore([], "meal", "toast", 1))

    assert speech(say("I made breakfast")) == "Who did that?"
    assert speech(say(kid="Ania")) == "What did you make?"
    say("toast")

    [entry] = stored(db_path)
    assert (entry["kid"], entry["level"], entry["points"]) == ("Ania", "simple", 2)


def test_a_name_that_does_not_resolve_is_asked_once_more_then_nothing_is_stored(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore([], "dishwasher_unload"))
    say("I unloaded the dishwasher")

    again = say(kid="Susie")
    given_up = say(kid="Susie")

    assert speech(again) == "Who did that?"
    assert speech(given_up) == "Sorry, I didn't catch the name. Ask a parent to add it."
    assert given_up["shouldEndSession"] is True
    assert stored(db_path) == []


def test_a_later_report_without_a_name_is_hers(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl C"], "dishwasher_unload"))
    llm.reply(chore([], "table_set"))

    say("Kasia unloaded the dishwasher")
    say("I also set the table")

    assert [e["kid"] for e in stored(db_path)] == ["Kasia", "Kasia"]


def test_thats_wrong_undoes_every_entry_of_the_last_report(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl C"], "table_set"))
    llm.reply(chore(["Girl C"], "dishwasher_unload"), chore(["Girl C"], "pet_or_plants"))
    say("Kasia set the table")
    say("Kasia unloaded the dishwasher and fed the cat")

    response = say(intent="UndoIntent")

    assert [e["status"] for e in stored(db_path)] == ["ok", "undone", "undone"]
    assert speech(response).startswith("OK, I've taken that back.")
    assert response["shouldEndSession"] is False


def test_thats_wrong_during_a_question_drops_the_report_and_keeps_the_earlier_one(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl C"], "table_set"))
    llm.reply(chore(["Girl C"], "meal"))
    say("Kasia set the table")
    say("Kasia made supper")

    say(intent="UndoIntent")

    assert [e["status"] for e in stored(db_path)] == ["ok"]


def test_a_chore_for_herself_is_stored_with_no_points(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl B"], "self", "her own room"))

    response = say("Ania tidied her own room")

    [entry] = stored(db_path)
    assert (entry["chore"], entry["status"], entry["points"], entry["level"]) == ("self", "self", 0, None)
    assert speech(response) == f"Got it. Ania: that's for you, so it doesn't score. {ANYTHING_ELSE}"


@pytest.mark.parametrize(
    "extracted, expected",
    [
        (chore(["Girl A"], "meal", "pasta", 7), ("meal", "complex", 6)),
        (chore(["Girl A"], "vacuum", "", None), ("vacuum", "one room", 2)),
        (chore(["Girl A"], "free_points", "nothing", 3), ("other", "big job", 4)),
        (chore(["Girl A"], "dishwasher_unload", "", 3), ("dishwasher_unload", None, 2)),
    ],
)
def test_level_rules_override_the_model(say, llm: FakeLLM, db_path: Path, extracted, expected):
    llm.reply(extracted)

    say("Zosia did something")

    [entry] = stored(db_path)
    assert (entry["chore"], entry["level"], entry["points"]) == expected


@pytest.mark.parametrize("failure", [ValueError("Groq is down"), "this is not JSON"])
def test_an_llm_failure_stores_nothing_and_asks_to_try_again(say, llm: FakeLLM, db_path: Path, failure):
    llm.replies.append(failure)

    response = say("Zosia unloaded the dishwasher")

    assert speech(response) == "Sorry, I couldn't work that out just now. Please try again in a minute."
    assert response["shouldEndSession"] is True
    assert stored(db_path) == []


def test_a_slow_llm_times_out(say, llm: FakeLLM, db_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(extraction, "TIMEOUT_SECONDS", 0.05)
    llm.delay_seconds = 0.5
    llm.reply(chore(["Girl A"], "dishwasher_unload"))

    response = say("Zosia unloaded the dishwasher")

    assert speech(response).startswith("Sorry, I couldn't work that out")
    assert stored(db_path) == []


def test_a_report_with_no_chore_in_it_stores_nothing(say, llm: FakeLLM, db_path: Path):
    llm.reply()

    response = say("hello there")

    assert speech(response).startswith("Sorry, I didn't catch a chore in that.")
    assert response["shouldEndSession"] is False
    assert stored(db_path) == []


@pytest.mark.parametrize("intent", ["AMAZON.StopIntent", "AMAZON.CancelIntent", "AMAZON.NoIntent"])
def test_stop_cancel_and_no_end_the_session(say, intent: str):
    assert say(intent=intent)["shouldEndSession"] is True


def test_the_conversation_is_forgotten_when_the_session_ends(say, client, llm: FakeLLM, db_path: Path, tracker):
    llm.reply(chore(["Girl C"], "table_set"))
    say("Kasia set the table")

    say(intent="AMAZON.StopIntent")

    assert tracker.conversations == {}
