"""Reports through /alexa, with the LLM faked behind the real prompt and parser (plan: The gate)."""

import json
from pathlib import Path

import pytest

from app import extraction
from tests.conftest import KIDS, FakeLLM, alexa_body, chore, stored

ANYTHING_ELSE = "Anything else? Or say 'that's wrong'."
WHATS_YOUR_NAME = "What's your name?"
SAY_THE_NAMES = "Sorry, I didn't catch who did that. Please tell me again, with the names."


def speech(response) -> str:
    return response["outputSpeech"]["text"]


def elicited_slot(response) -> str | None:
    directives = response.get("directives", [])
    return directives[0]["slotToElicit"] if directives else None


def test_a_meal_is_stored_with_its_level_and_points_and_the_session_stays_open(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl A"], "meal", "scrambled eggs", 2))

    response = say("Zosia made scrambled eggs for everyone")

    [entry] = stored(db_path)
    assert (entry["kid"], entry["chore"], entry["level"], entry["points"]) == ("Zosia", "meal", "medium", 3)
    assert entry["status"] == "ok"
    assert "T" in entry["created_at"] and entry["created_at"].endswith("+00:00")  # ISO 8601 text, UTC
    assert entry["said_text"] == "Zosia made scrambled eggs for everyone"
    assert (
        speech(response)
        == f"Got it. Zosia: Prepare breakfast or supper, scrambled eggs, medium, 3 points. {ANYTHING_ELSE}"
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


def test_the_time_she_mentions_is_stored_for_each_girl_and_changes_nothing_else(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl B", "Girl C"], "dishwasher_unload", minutes=12.5))

    response = say("Ania and Kasia unloaded the dishwasher in twelve and a half minutes")

    assert [(e["kid"], e["points"], e["minutes"]) for e in stored(db_path)] == [("Ania", 1, 12.5), ("Kasia", 1, 12.5)]
    assert speech(response) == (
        f"Got it. Ania: Unload the dishwasher, 1 point. Kasia: Unload the dishwasher, 1 point. {ANYTHING_ELSE}"
    )


def test_a_report_without_a_time_is_stored_without_asking_for_it(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl A"], "dishwasher_unload"))

    say("Zosia unloaded the dishwasher")

    assert [e["minutes"] for e in stored(db_path)] == [None]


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
    assert 'Girl A made breakfast\nAsked "What did you make?", the answer was: pancakes from scratch' in second_prompt
    assert "Zosia" not in second_prompt
    [entry] = stored(db_path)
    assert (entry["kid"], entry["level"], entry["points"]) == ("Zosia", "complex", 6)
    assert speech(response).startswith("Got it. Zosia: Prepare breakfast or supper, pancakes from scratch")


def test_a_detail_still_unclear_after_the_question_is_level_1(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl A"], "meal_cleanup"))
    llm.reply(chore(["Girl A"], "meal_cleanup"))

    assert speech(say("Zosia cleaned up")) == "Was it a small, normal or big clean-up?"
    say("I don't know")

    [entry] = stored(db_path)
    assert (entry["level"], entry["points"]) == ("small", 3)


def test_no_name_asks_hers_and_the_answer_completes_the_entry_without_another_llm_call(
    say, llm: FakeLLM, db_path: Path
):
    llm.reply(chore([], "dishwasher_unload"))

    question = say("I unloaded the dishwasher")
    say(kid="Kasha")

    assert speech(question) == WHATS_YOUR_NAME
    assert elicited_slot(question) == "kid"
    assert len(llm.prompts) == 1
    assert [(e["kid"], e["chore"]) for e in stored(db_path)] == [("Kasia", "dishwasher_unload")]


def test_the_name_is_asked_before_the_detail(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore([], "meal"))
    llm.reply(chore([], "meal", "toast", 1))

    assert speech(say("I made breakfast")) == WHATS_YOUR_NAME
    assert speech(say(kid="Ania")) == "What did you make?"
    say("toast")

    [entry] = stored(db_path)
    assert (entry["kid"], entry["level"], entry["points"]) == ("Ania", "simple", 2)


def test_a_name_that_does_not_resolve_is_asked_once_more_then_nothing_is_stored(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore([], "dishwasher_unload"))
    say("I unloaded the dishwasher")

    again = say(kid="Susie")
    given_up = say(kid="Susie")

    assert speech(again) == "Sorry, I didn't catch your name. What's your name?"
    assert speech(given_up) == "Sorry, I didn't catch the name. Ask a parent to add it."
    assert given_up["shouldEndSession"] is True
    assert stored(db_path) == []


def test_a_report_naming_one_girl_does_not_tell_who_is_speaking(say, llm: FakeLLM, db_path: Path):
    # A session the routine opened is shared: the next "I" may be her sister
    llm.reply(chore(["Girl C"], "dishwasher_unload"))
    llm.reply(chore([], "table_set"))
    say("Kasia unloaded the dishwasher")

    assert speech(say("I set the table")) == WHATS_YOUR_NAME
    say(kid="Ania")

    assert [e["kid"] for e in stored(db_path)] == ["Kasia", "Ania"]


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


@pytest.mark.parametrize(
    "extracted, flagged",
    [
        (chore(["Girl A"], "other", "washed the car", 1), True),
        (chore(["Girl A"], "meal", "pasta with a sauce", 3), True),  # 6 points: more than 5
        (chore(["Girl A", "Girl B"], "meal", "pasta with a sauce", 3), False),  # 3 points each
        (chore(["Girl A"], "meal_cleanup", "after supper", 3), False),  # 5 points
        (chore(["Girl A"], "self", "her own room"), False),
    ],
)
def test_an_entry_for_other_or_worth_more_than_5_points_is_flagged(
    say, llm: FakeLLM, db_path: Path, extracted, flagged
):
    llm.reply(extracted)

    say("Zosia did something")

    assert {bool(e["flagged"]) for e in stored(db_path)} == {flagged}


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


def test_the_conversation_is_forgotten_when_the_session_ends(say, llm: FakeLLM, tracker):
    llm.reply(chore(["Girl C"], "table_set"))
    say("Kasia set the table")

    say(intent="AMAZON.StopIntent")

    assert tracker.conversations == {}


@pytest.mark.parametrize(
    "extracted",
    [
        chore([], "dishwasher_unload", unknown=["Susie"]),
        chore(["Girl A"], "dishwasher_unload", unknown=["Susie"]),
        chore(["Susie"], "dishwasher_unload"),  # a misheard name the model left in kids
    ],
)
def test_an_unrecognised_name_drops_the_report_and_asks_for_it_again(say, llm: FakeLLM, db_path: Path, extracted):
    llm.reply(chore(["Girl C"], "table_set"))
    llm.reply(extracted)
    say("Kasia set the table")

    response = say("Zosia and Susie unloaded the dishwasher")

    assert speech(response) == SAY_THE_NAMES
    assert response["shouldEndSession"] is False
    assert [e["kid"] for e in stored(db_path)] == ["Kasia"]


def test_a_girl_and_i_is_split_with_the_speaker_known_in_the_conversation(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore([], "table_set"))
    llm.reply(chore(["Girl A"], "dishwasher_unload", speaker=True))
    say("I set the table")
    say(kid="Kasia")

    say("Zosia and I unloaded the dishwasher")

    assert [(e["kid"], e["points"]) for e in stored(db_path)][1:] == [("Zosia", 1), ("Kasia", 1)]


def test_a_girl_and_i_asks_the_speakers_name_and_splits(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl A"], "dishwasher_unload", speaker=True))

    assert speech(say("Zosia and I unloaded the dishwasher")) == WHATS_YOUR_NAME
    say(kid="Kasia")

    assert [(e["kid"], e["points"]) for e in stored(db_path)] == [("Zosia", 1), ("Kasia", 1)]


def test_the_name_she_gave_stays_hers_after_a_report_about_her_sister(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore([], "dishwasher_unload"))
    llm.reply(chore(["Girl A"], "table_set"))
    llm.reply(chore([], "pet_or_plants"))
    say("I unloaded the dishwasher")
    say(kid="Kasia")

    say("Zosia set the table")
    response = say("I fed the cat")

    assert speech(response).startswith("Got it. Kasia")
    assert [e["kid"] for e in stored(db_path)] == ["Kasia", "Zosia", "Kasia"]


def test_a_girl_named_twice_in_one_chore_gets_one_entry(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl A", "Girl A"], "dishwasher_unload"))

    say("Zosia, yes Zosia, unloaded the dishwasher")

    assert [(e["kid"], e["points"]) for e in stored(db_path)] == [("Zosia", 2)]


def test_kids_null_from_the_model_means_nobody_was_named(say, llm: FakeLLM):
    llm.replies.append('{"entries": [{"kids": null, "chore": "dishwasher_unload", "detail": "", "level": null}]}')

    assert speech(say("I unloaded the dishwasher")) == WHATS_YOUR_NAME


def test_the_name_alexa_resolved_is_used_over_what_it_heard(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore([], "dishwasher_unload"))
    say("I unloaded the dishwasher")

    say(kid="Casha", kid_resolved_to="Kasia")

    assert [e["kid"] for e in stored(db_path)] == ["Kasia"]


@pytest.mark.parametrize("intent", ["AMAZON.FallbackIntent", "AMAZON.HelpIntent"])
def test_another_intent_during_a_question_drops_it_so_the_next_report_is_new(
    say, llm: FakeLLM, db_path: Path, intent: str
):
    llm.reply(chore([], "dishwasher_unload"))
    llm.reply(chore(["Girl C"], "table_set"))
    say("I unloaded the dishwasher")

    say(intent=intent)
    say("Kasia set the table")

    assert [(e["kid"], e["chore"]) for e in stored(db_path)] == [("Kasia", "table_set")]


def test_after_thats_wrong_the_name_is_asked_again(say, llm: FakeLLM):
    llm.reply(chore([], "table_set"))
    llm.reply(chore([], "table_set"))
    say("I set the table")
    say(kid="Kasia")
    say(intent="UndoIntent")

    assert speech(say("I set the table")) == WHATS_YOUR_NAME


def test_a_session_the_skill_ends_itself_is_forgotten(say, llm: FakeLLM, tracker):
    llm.replies.append(ValueError("Groq is down"))

    say("Zosia unloaded the dishwasher")

    assert tracker.conversations == {}


def test_an_alexa_error_report_without_a_session_is_accepted(client, say):
    body = json.loads(alexa_body(intent=None))
    del body["session"]
    body["request"] = {**body["request"], "type": "System.ExceptionEncountered", "error": {"type": "INVALID_RESPONSE"}}

    response = client.post("/alexa", json=body)

    assert response.status_code == 200
    assert response.json()["response"] == {}


def test_one_answer_scores_two_meals_separately(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl A"], "meal"), chore(["Girl B"], "meal"))
    llm.reply(chore(["Girl A"], "meal", "pancakes from scratch", 3), chore(["Girl B"], "meal", "toast", 1))

    say("Zosia made breakfast and Ania made supper")
    say("pancakes from scratch and toast")

    assert [(e["kid"], e["level"], e["points"]) for e in stored(db_path)] == [
        ("Zosia", "complex", 6),
        ("Ania", "simple", 2),
    ]


def test_an_answer_showing_the_meal_was_for_herself_does_not_score(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl C"], "meal"))
    llm.reply(chore(["Girl C"], "self", "cereal for herself"))

    say("Kasia made breakfast")
    say("just cereal for me")

    [entry] = stored(db_path)
    assert (entry["chore"], entry["status"], entry["points"]) == ("self", "self", 0)


def test_a_chore_mentioned_only_in_the_answer_is_stored_too(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl A"], "meal"))
    llm.reply(chore(["Girl A"], "meal", "toast", 1), chore([], "dishwasher_load"))

    say("Zosia made breakfast")
    # The speaker is known once a report is stored, so this "I" is asked about
    assert speech(say("toast, and I loaded the dishwasher")) == WHATS_YOUR_NAME
    say(kid="Zosia")

    assert [(e["kid"], e["chore"]) for e in stored(db_path)] == [("Zosia", "meal"), ("Zosia", "dishwasher_load")]


def test_an_unrecognised_name_in_the_detail_answer_drops_the_report(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore([], "meal"))
    llm.reply(chore([], "meal", "toast", 1), chore([], "table_set", unknown=["Susie"]))

    say("I made breakfast")
    say(kid="Ania")

    assert speech(say("toast, and Susie set the table")) == SAY_THE_NAMES
    assert stored(db_path) == []


def test_null_detail_from_the_model_means_not_said(say, llm: FakeLLM, db_path: Path):
    llm.replies.append(
        '{"entries": [{"kids": ["Girl A"], "chore": "dishwasher_unload", "detail": null, "level": null}]}'
    )

    say("Zosia unloaded the dishwasher")

    assert [e["detail"] for e in stored(db_path)] == [""]


def test_placeholders_in_the_detail_are_turned_back_into_names(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl A"], "meal", "toast for Girl B", 1))

    response = say("Zosia made toast for Ania")

    assert [e["detail"] for e in stored(db_path)] == ["toast for Ania"]
    assert "Girl" not in speech(response)


def test_an_empty_second_reading_keeps_the_first_readings_extraction(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl A"], "meal"))
    llm.reply()

    say("Zosia made breakfast")
    say("toast")

    [entry] = stored(db_path)
    assert '"chore":"meal"' in entry["extraction_json"]


def test_a_meal_and_a_cleanup_without_detail_get_both_questions_then_one_second_reading(
    say, llm: FakeLLM, db_path: Path
):
    llm.reply(chore(["Girl A"], "meal"), chore(["Girl A"], "meal_cleanup"))
    llm.reply(chore(["Girl A"], "meal", "pasta", 3), chore(["Girl A"], "meal_cleanup", "after pasta", 3))

    assert speech(say("Zosia made supper and cleaned up")) == "What did you make?"
    assert speech(say("pasta with sauce")) == "Was it a small, normal or big clean-up?"
    say("after the pasta")

    assert len(llm.prompts) == 2
    assert (
        'the answer was: pasta with sauce\nAsked "Was it a small, normal or big clean-up?", the answer was: after'
        in llm.prompts[1]
    )
    assert [(e["chore"], e["points"]) for e in stored(db_path)] == [("meal", 6), ("meal_cleanup", 5)]


@pytest.mark.parametrize(
    ("intent", "report", "sent"),
    [
        ("GirlAReportIntent", "prepared sandwiches", "Girl A prepared sandwiches"),
        ("GirlCReportIntent", "and Ania prepared sandwiches", "Girl C and Girl B prepared sandwiches"),
    ],
)
def test_a_report_starting_with_a_girls_name_keeps_the_name(say, llm: FakeLLM, intent: str, report: str, sent: str):
    llm.reply(chore(["Girl A"], "meal", "sandwiches", 1))

    say(report, intent=intent)

    assert f"Report:\n{sent}" in llm.prompts[0]


def test_cleaning_the_kitchen_asks_the_size_and_scores_it(say, llm: FakeLLM, db_path: Path):
    llm.reply(chore(["Girl C"], "meal_cleanup"))
    llm.reply(chore(["Girl C"], "meal_cleanup", level=3))

    assert speech(say("cleaned the kitchen", intent="GirlCReportIntent")) == "Was it a small, normal or big clean-up?"
    say("big")

    [entry] = stored(db_path)
    assert (entry["kid"], entry["level"], entry["points"]) == ("Kasia", "big", 5)


def test_an_unlisted_chore_asks_the_size(say, llm: FakeLLM):
    llm.reply(chore(["Girl A"], "other", "cleaned the car"))

    assert speech(say("Zosia cleaned the car")) == "Was it a quick job, some effort or a big job?"
