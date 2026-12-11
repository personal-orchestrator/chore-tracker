"""Goals, the week and the month, who's next (plan: Goals), from entries in the real store; /standings over HTTP."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.catalogue import load_catalogue
from app.conversation import WHAT_DID_YOU_DO
from app.kids import Kid, Kids
from app.standings import TIMEZONE, KidPoints, Next, Standings, compute
from app.standings_speech import next_up as next_up_sentence
from app.standings_speech import standings_speech, with_sentences
from app.store import EntryStore
from tests.conftest import KIDS, FakeLLM, add_entry, chore

CATALOGUE = load_catalogue(Path("config/catalogue.yaml"))
# Wednesday 2026-12-16, the first full week: it runs from Sunday the 13th to Saturday the 19th
NOW = datetime(2026, 12, 16, 17, 0, tzinfo=TIMEZONE)


@pytest.fixture
def store(db_path: Path) -> EntryStore:
    return EntryStore(db_path)


def standings_at(store: EntryStore, now: datetime = NOW, kids: list[Kid] = KIDS) -> Standings:
    return compute(store.counted(), Kids(kids), CATALOGUE, now)


def next_up(store: EntryStore, now: datetime = NOW) -> Next:
    result = standings_at(store, now).next
    assert result is not None
    return result


def on(day: int, hour: int = 12, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=TIMEZONE)


def named[K: KidPoints](kids: list[K], name: str) -> K:
    return next(k for k in kids if k.name == name)


def test_points_count_against_her_goal_this_week_only(store: EntryStore):
    add_entry(store, "Kasia", "table_set", 1, on(12, 23, 50))  # Saturday: the week before
    add_entry(store, "Kasia", "dishwasher_unload", 2, on(13, 0, 10))  # Sunday: this week
    add_entry(store, "Kasia", "dishwasher_unload", 18, on(15))

    kasia = named(standings_at(store).kids, "Kasia")

    assert (kasia.points, kasia.goal, kasia.reached) == (20, 20, True)


def test_rejected_undone_and_self_entries_do_not_count(store: EntryStore):
    for status in ("rejected", "undone", "self"):
        add_entry(store, "Kasia", "table_set", 5, on(14), status)

    result = standings_at(store)

    assert named(result.kids, "Kasia").points == 0
    assert named(result.kids, "Kasia").last_entry is None
    assert result.recent == []


def test_last_weeks_verdict_uses_the_goal_in_force_then(store: EntryStore):
    add_entry(store, "Zosia", "meal", 40, on(15))  # this week, judged next Sunday
    kids = [k.model_copy(update={"weekly_goals": {date(2026, 12, 13): 40, date(2026, 12, 20): 50}}) for k in KIDS]

    result = standings_at(store, on(21), kids)  # Monday of the next week, after the goal changed

    zosia = named(result.last_week.kids, "Zosia")
    assert (result.last_week.start, result.last_week.end) == (date(2026, 12, 13), date(2026, 12, 19))
    assert (zosia.points, zosia.goal, zosia.reached) == (40, 40, True)
    assert result.last_week.total == 40
    assert named(result.kids, "Zosia").goal == 50


def test_a_week_before_the_first_goal_has_no_verdict(store: EntryStore):
    add_entry(store, "Ania", "table_set", 1, on(10))

    result = standings_at(store, on(14))

    ania = named(result.last_week.kids, "Ania")
    assert (ania.points, ania.goal, ania.reached) == (1, None, None)


def test_the_familys_month_and_last_month(store: EntryStore):
    add_entry(store, "Zosia", "meal", 200, datetime(2027, 1, 20, tzinfo=TIMEZONE))
    add_entry(store, "Ania", "meal", 120, datetime(2027, 1, 31, 23, 30, tzinfo=TIMEZONE))
    add_entry(store, "Kasia", "table_set", 3, datetime(2027, 2, 1, 0, 30, tzinfo=TIMEZONE))

    result = standings_at(store, datetime(2027, 2, 3, tzinfo=TIMEZONE))

    january = result.last_month
    assert (january.start, january.end, january.points, january.goal, january.reached) == (
        date(2027, 1, 1),
        date(2027, 1, 31),
        320,
        300,
        True,
    )
    assert (result.month.points, result.month.goal, result.month.reached) == (3, 300, False)


def test_december_is_shown_without_a_family_goal(store: EntryStore):
    december = standings_at(store).month

    assert (december.goal, december.reached) == (None, None)


def test_whos_next_is_the_lowest_progress_below_her_goal(store: EntryStore):
    add_entry(store, "Kasia", "table_set", 10, on(14))  # 10 of 20: half
    add_entry(store, "Ania", "table_set", 12, on(14))  # 12 of 30: 40%
    add_entry(store, "Zosia", "table_set", 40, on(14))  # reached

    assert next_up(store).kid == "Ania"


def test_a_tie_goes_to_the_oldest_last_entry_then_to_the_older_girl(store: EntryStore):
    add_entry(store, "Kasia", "table_set", 1, on(1))
    add_entry(store, "Ania", "table_set", 1, on(2))
    # Sunday morning: all at zero; Zosia never reported, so hers is oldest
    assert next_up(store, on(13, 8)).kid == "Zosia"

    add_entry(store, "Zosia", "table_set", 1, on(3))
    assert next_up(store, on(13, 8)).kid == "Kasia"


def test_with_no_entries_at_all_the_tie_goes_to_the_oldest_girl(store: EntryStore):
    # The first morning, Sunday 2026-12-13, once chores.db is new
    assert next_up(store, on(13, 8)).kid == "Zosia"


def test_nobody_is_next_when_all_three_reached_their_goals(store: EntryStore):
    for name, points in (("Kasia", 20), ("Ania", 30), ("Zosia", 40)):
        add_entry(store, name, "meal", points, on(14))

    assert standings_at(store).next is None


def test_the_suggestion_is_what_she_did_longest_ago_never_first_and_not_done_today(store: EntryStore):
    eight_year_old_chores = [c.id for c in CATALOGUE.chores if c.min_age is not None and c.min_age <= 8]
    for day, chore_id in enumerate(eight_year_old_chores, start=1):  # she did all of them, the first longest ago
        add_entry(store, "Kasia", chore_id, 0.1, on(day))
    for name in ("Ania", "Zosia"):
        add_entry(store, name, "meal", 50, on(14))

    assert next_up(store).chore == CATALOGUE.chore_or_other(eight_year_old_chores[0]).name

    add_entry(store, "Zosia", eight_year_old_chores[0], 1, on(16, 9))  # a sister did it this morning
    assert next_up(store).chore == CATALOGUE.chore_or_other(eight_year_old_chores[1]).name


def test_recent_holds_the_last_48_hours_in_local_time(store: EntryStore):
    add_entry(store, "Ania", "table_set", 1, NOW - timedelta(hours=49))
    add_entry(store, "Ania", "dishwasher_unload", 2, NOW - timedelta(hours=47))

    [recent] = standings_at(store).recent

    assert (recent.chore, recent.points, recent.at.utcoffset()) == ("Unload the dishwasher", 2, timedelta(hours=1))


def test_standings_need_the_bearer_token(client: TestClient):
    assert client.get("/standings").status_code == 401
    assert client.get("/standings", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_standings_over_http_carry_the_plans_format(client: TestClient, store: EntryStore):
    add_entry(store, "Kasia", "table_set", 1, datetime.now(UTC))

    body = client.get("/standings", headers={"Authorization": "Bearer test-token"}).json()

    assert set(body) == {"week", "month", "last_week", "last_month", "next", "kids", "recent", "verdict", "next_up"}
    assert set(body["week"]) == {"from", "to"}
    assert set(body["last_week"]) == {"from", "to", "total", "kids"}
    assert set(body["kids"][0]) == {"name", "points", "goal", "reached", "last_entry"}
    assert set(body["recent"][0]) == {"id", "kid", "chore", "detail", "points", "flagged", "at"}
    assert set(body["month"]) == set(body["last_month"]) == {"from", "to", "points", "goal", "reached"}
    assert set(body["last_week"]["kids"][0]) == {"name", "points", "goal", "reached"}
    assert set(body["kids"][-1]["last_entry"]) == {"chore", "points", "at"}  # Kasia, the youngest, reported


def test_a_week_off_has_no_verdict(store: EntryStore):
    weeks = {date(2026, 12, 13): 20, date(2026, 12, 20): None, date(2026, 12, 27): 20}
    kids = [k.model_copy(update={"weekly_goals": weeks}) for k in KIDS]

    result = standings_at(store, on(27, 19), kids)

    assert {(k.goal, k.reached) for k in result.last_week.kids} == {(None, None)}
    assert standings_speech(result, on(27, 19)).startswith("Zosia has 0 of 20.")


def speech_at(store: EntryStore, now: datetime) -> str:
    return standings_speech(standings_at(store, now), now)


def test_on_sunday_the_speech_starts_with_last_weeks_verdict(store: EntryStore):
    add_entry(store, "Zosia", "meal", 40, on(15))
    add_entry(store, "Ania", "meal", 30, on(16))
    add_entry(store, "Kasia", "table_set", 17.5, on(19, 23, 50))

    assert speech_at(store, on(20, 19)).startswith(
        "Last week Zosia and Ania reached their goals. Kasia had 17 of 20. Zosia has 0 of 40."
    )
    assert "Last week" not in speech_at(store, on(21, 19))


def test_the_month_is_judged_on_the_sunday_after_it_ended(store: EntryStore):
    add_entry(store, "Zosia", "meal", 320, datetime(2027, 1, 20, tzinfo=TIMEZONE))

    first_sunday = speech_at(store, datetime(2027, 2, 7, 19, tzinfo=TIMEZONE))
    next_sunday = speech_at(store, datetime(2027, 2, 14, 19, tzinfo=TIMEZONE))

    assert "In January the family did 320 of 300. Goal reached!" in first_sunday
    assert "In January" not in next_sunday


def test_before_the_first_goal_only_points_are_said(store: EntryStore):
    add_entry(store, "Kasia", "table_set", 1, on(12, 9))

    assert speech_at(store, on(12, 19)) == (
        "Zosia has 0 points. Ania has 0 points. Kasia has 1 point. The family has 1 point this month."
    )


def test_points_are_said_rounded_down_and_next_up_with_her_chore(store: EntryStore):
    add_entry(store, "Kasia", "table_set", 19.5, on(14))
    add_entry(store, "Zosia", "meal", 40, on(14))
    add_entry(store, "Ania", "meal", 30, on(14))

    suggestion = next_up(store).chore
    assert suggestion is not None
    assert speech_at(store, NOW) == (
        "Zosia has 40 of 40, goal reached! Ania has 30 of 30, goal reached! Kasia has 19 of 20. "
        f"The family has 89 points this month. Next up: Kasia, {suggestion.lower()}."
    )


def test_when_every_chore_she_could_do_was_done_today_only_her_name_is_said(store: EntryStore):
    for catalogue_chore in CATALOGUE.chores:
        add_entry(store, "Zosia", catalogue_chore.id, 0.1, on(16, 8))
    for name, points in (("Ania", 30), ("Zosia", 40)):
        add_entry(store, name, "meal", points, on(14))

    assert next_up(store) == Next(kid="Kasia", chore=None)
    assert speech_at(store, NOW).endswith("Next up: Kasia.")


def test_when_all_reached_their_goals_nobody_is_next(store: EntryStore):
    for name, points in (("Kasia", 20), ("Ania", 30), ("Zosia", 40)):
        add_entry(store, name, "meal", points, on(14))

    assert speech_at(store, NOW).endswith("You've all reached your goals!")


def test_opening_the_skill_says_the_standings_and_keeps_the_session_open(say, store: EntryStore):
    add_entry(store, "Kasia", "table_set", 1, datetime.now(UTC))

    response = say(intent=None)

    assert "Kasia has 1" in response["outputSpeech"]["text"]
    assert response["outputSpeech"]["text"].endswith(WHAT_DID_YOU_DO)
    assert response["shouldEndSession"] is False
    assert response["reprompt"]["outputSpeech"]["text"] == WHAT_DID_YOU_DO


def test_asking_whos_next_says_the_standings_and_drops_a_waiting_question(say, llm: FakeLLM, tracker):
    llm.reply(chore([], "table_set"))
    say("I set the table")  # asks her name

    response = say(intent="StandingsIntent")

    expected = standings_speech(tracker.standings(datetime.now(UTC)), datetime.now(UTC))
    assert response["outputSpeech"]["text"] == f"{expected} {WHAT_DID_YOU_DO}"
    assert "Zosia has" in expected
    assert response["shouldEndSession"] is False
    assert tracker.conversation("session-1").pending is None


def test_standings_carry_the_sentences_alexa_says(store: EntryStore):
    add_entry(store, "Zosia", "meal", 40, on(15))
    add_entry(store, "Kasia", "table_set", 17.5, on(19))
    sunday = standings_at(store, on(20, 19))

    spoken = with_sentences(sunday)

    assert spoken.verdict == "Last week Zosia reached her goal. Ania had 0 of 30. Kasia had 17 of 20."
    assert speech_at(store, on(20, 19)).startswith(spoken.verdict)
    assert spoken.next_up == next_up_sentence(sunday)
    assert speech_at(store, on(20, 19)).endswith(spoken.next_up)
