"""Goals, the week and the month, who's next (plan: Goals), from entries in the real store; /standings over HTTP."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.catalogue import load_catalogue
from app.kids import Kid, Kids
from app.standings import TIMEZONE, Next, Standings, standings
from app.store import Entry, EntryStore
from tests.conftest import KIDS

CATALOGUE = load_catalogue(Path("config/catalogue.yaml"))
# Wednesday 2026-12-16, the first full week: it runs from Sunday the 13th to Saturday the 19th
NOW = datetime(2026, 12, 16, 17, 0, tzinfo=TIMEZONE)


@pytest.fixture
def store(db_path: Path) -> EntryStore:
    return EntryStore(db_path)


def add(store: EntryStore, kid: str, chore: str, points: float, at: datetime, status: str = "ok") -> None:
    entry = Entry(at.astimezone(UTC).isoformat(), kid, chore, "", None, points, "", "{}", status, False, "s")
    store.add([entry])


def standings_at(store: EntryStore, now: datetime = NOW, kids: list[Kid] = KIDS) -> Standings:
    return standings(store.counted(), Kids(kids), CATALOGUE, now)


def next_up(store: EntryStore, now: datetime = NOW) -> Next:
    result = standings_at(store, now).next
    assert result is not None
    return result


def on(day: int, hour: int = 12, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=TIMEZONE)


def kid(result: Standings, name: str):
    return next(k for k in result.kids if k.name == name)


def test_points_count_against_her_goal_this_week_only(store: EntryStore):
    add(store, "Kasia", "table_set", 1, on(12, 23, 50))  # Saturday: the week before
    add(store, "Kasia", "dishwasher_unload", 2, on(13, 0, 10))  # Sunday: this week
    add(store, "Kasia", "dishwasher_unload", 18, on(15))

    kasia = kid(standings_at(store), "Kasia")

    assert (kasia.points, kasia.goal, kasia.reached) == (20, 20, True)


def test_rejected_undone_and_self_entries_do_not_count(store: EntryStore):
    for status in ("rejected", "undone", "self"):
        add(store, "Kasia", "table_set", 5, on(14), status)

    result = standings_at(store)

    assert kid(result, "Kasia").points == 0
    assert kid(result, "Kasia").last_entry is None
    assert result.recent == []


def test_last_weeks_verdict_uses_the_goal_in_force_then(store: EntryStore):
    add(store, "Zosia", "meal", 40, on(15))  # this week, judged next Sunday
    kids = [k.model_copy(update={"weekly_goals": {date(2026, 12, 13): 40, date(2026, 12, 20): 50}}) for k in KIDS]

    result = standings_at(store, on(21), kids)  # Monday of the next week, after the goal changed

    zosia = next(k for k in result.last_week.kids if k.name == "Zosia")
    assert (result.last_week.start, result.last_week.end) == (date(2026, 12, 13), date(2026, 12, 19))
    assert (zosia.points, zosia.goal, zosia.reached) == (40, 40, True)
    assert result.last_week.total == 40
    assert kid(result, "Zosia").goal == 50


def test_a_week_before_the_first_goal_has_no_verdict(store: EntryStore):
    add(store, "Ania", "table_set", 1, on(10))

    result = standings_at(store, on(14))

    ania = next(k for k in result.last_week.kids if k.name == "Ania")
    assert (ania.points, ania.goal, ania.reached) == (1, None, None)


def test_the_familys_month_and_last_month(store: EntryStore):
    add(store, "Zosia", "meal", 200, datetime(2027, 1, 20, tzinfo=TIMEZONE))
    add(store, "Ania", "meal", 120, datetime(2027, 1, 31, 23, 30, tzinfo=TIMEZONE))
    add(store, "Kasia", "table_set", 3, datetime(2027, 2, 1, 0, 30, tzinfo=TIMEZONE))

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
    assert (standings_at(store).month.goal, standings_at(store).month.reached) == (None, None)


def test_whos_next_is_the_lowest_progress_below_her_goal(store: EntryStore):
    add(store, "Kasia", "table_set", 10, on(14))  # 10 of 20: half
    add(store, "Ania", "table_set", 12, on(14))  # 12 of 30: 40%
    add(store, "Zosia", "table_set", 40, on(14))  # reached

    assert next_up(store).kid == "Ania"


def test_a_tie_goes_to_the_oldest_last_entry_then_to_the_older_girl(store: EntryStore):
    add(store, "Kasia", "table_set", 1, on(1))
    add(store, "Ania", "table_set", 1, on(2))
    # Sunday morning: all at zero; Zosia never reported, so hers is oldest
    assert next_up(store, on(13, 8)).kid == "Zosia"

    add(store, "Zosia", "table_set", 1, on(3))
    assert next_up(store, on(13, 8)).kid == "Kasia"


def test_nobody_is_next_when_all_three_reached_their_goals(store: EntryStore):
    for name, points in (("Kasia", 20), ("Ania", 30), ("Zosia", 40)):
        add(store, name, "meal", points, on(14))

    assert standings_at(store).next is None


def test_the_suggestion_is_what_she_did_longest_ago_never_first_and_not_done_today(store: EntryStore):
    eight_year_old_chores = [c.id for c in CATALOGUE.chores if c.min_age is not None and c.min_age <= 8]
    for day, chore in enumerate(eight_year_old_chores, start=1):  # she did all of them, the first longest ago
        add(store, "Kasia", chore, 0.1, on(day))
    for name in ("Ania", "Zosia"):
        add(store, name, "meal", 50, on(14))

    assert next_up(store).chore == CATALOGUE.chore_or_other(eight_year_old_chores[0]).name

    add(store, "Zosia", eight_year_old_chores[0], 1, on(16, 9))  # a sister did it this morning
    assert next_up(store).chore == CATALOGUE.chore_or_other(eight_year_old_chores[1]).name


def test_the_suggestion_is_one_she_is_old_enough_for(store: EntryStore):
    for name in ("Ania", "Zosia"):
        add(store, name, "meal", 50, on(14))

    suggested = next(c for c in CATALOGUE.chores if c.name == next_up(store).chore)

    assert suggested.min_age is not None and suggested.min_age <= 8


def test_recent_holds_the_last_48_hours_in_local_time(store: EntryStore):
    add(store, "Ania", "table_set", 1, NOW - timedelta(hours=49))
    add(store, "Ania", "dishwasher_unload", 2, NOW - timedelta(hours=47))

    [recent] = standings_at(store).recent

    assert (recent.chore, recent.points, recent.at.utcoffset()) == ("Unload the dishwasher", 2, timedelta(hours=1))


def test_standings_need_the_bearer_token(client: TestClient):
    assert client.get("/standings").status_code == 401
    assert client.get("/standings", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_standings_over_http_carry_the_plans_format(client: TestClient, store: EntryStore):
    add(store, "Kasia", "table_set", 1, datetime.now(UTC))

    body = client.get("/standings", headers={"Authorization": "Bearer test-token"}).json()

    assert set(body) == {"week", "month", "last_week", "last_month", "next", "kids", "recent"}
    assert set(body["week"]) == {"from", "to"}
    assert set(body["last_week"]) == {"from", "to", "total", "kids"}
    assert set(body["kids"][0]) == {"name", "points", "goal", "reached", "last_entry"}
    assert set(body["recent"][0]) == {"id", "kid", "chore", "detail", "points", "flagged", "at"}
