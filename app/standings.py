"""Weekly goals, the family's month and who's next (plan: Goals), computed from the stored entries on every read.

Only entries with status ok count, for every figure here.
"""

from collections.abc import Mapping
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from app.catalogue import Catalogue
from app.kids import Kid, Kids
from app.store import Entry

TIMEZONE = ZoneInfo("Europe/Warsaw")
FIRST_DAY_OF_WEEK = 6  # Sunday, as date.weekday() counts: the rewards are talked over on Sunday
RECENT = timedelta(hours=48)


class Period(BaseModel):
    start: date = Field(serialization_alias="from")
    end: date = Field(serialization_alias="to")

    def contains(self, day: date) -> bool:
        return self.start <= day <= self.end


class KidPoints(BaseModel):
    name: str
    points: float
    goal: int | None  # None: no goal in force yet, so no verdict
    reached: bool | None

    @property
    def behind(self) -> bool:
        return self.goal is not None and not self.reached


class LastEntry(BaseModel):
    chore: str
    points: float
    at: datetime


class KidStanding(KidPoints):
    last_entry: LastEntry | None

    def progress(self, never: datetime) -> tuple[float, datetime]:
        """How far she is towards her goal, then when she last reported: the order for who's next."""
        assert self.goal is not None  # only girls with a goal are compared
        return self.points / self.goal, self.last_entry.at if self.last_entry else never


class ClosedWeek(Period):
    total: float
    kids: list[KidPoints]


class Month(Period):
    points: float
    goal: int | None
    reached: bool | None


class Next(BaseModel):
    kid: str
    chore: str | None  # None: every chore she is old enough for was already done today


class RecentEntry(BaseModel):
    id: int
    kid: str
    chore: str
    detail: str
    points: float
    flagged: bool
    at: datetime


class Standings(BaseModel):
    week: Period
    month: Month
    last_week: ClosedWeek
    last_month: Month
    next: Next | None  # None: all three reached their goals
    kids: list[KidStanding]
    recent: list[RecentEntry]


def judged_kids(kids: list[KidPoints]) -> list[KidPoints]:
    """The girls a verdict is given for."""
    return [kid for kid in kids if kid.goal is not None]


def in_force(goals: Mapping[date, int | None], start: date) -> int | None:
    """The goal for a period starting on `start`: the latest one dated on or before it, so a change never rewrites a
    verdict already given."""
    dated = [day for day in goals if day <= start]
    return goals[max(dated)] if dated else None


def week_of(day: date) -> Period:
    start = day - timedelta(days=(day.weekday() - FIRST_DAY_OF_WEEK) % 7)
    return Period(start=start, end=start + timedelta(days=6))


def month_of(day: date) -> Period:
    start = day.replace(day=1)
    next_month = (start + timedelta(days=31)).replace(day=1)
    return Period(start=start, end=next_month - timedelta(days=1))


def local_day(entry: Entry) -> date:
    return entry.created_at.astimezone(TIMEZONE).date()


def points_in(entries: list[Entry], period: Period, kid: str | None = None) -> float:
    total = sum(e.points for e in entries if period.contains(local_day(e)) and (kid is None or e.kid == kid))
    return round(total, 1)


def reached(points: float, goal: int | None) -> bool | None:
    return None if goal is None else points >= goal


def compute(entries: list[Entry], kids: Kids, catalogue: Catalogue, now: datetime) -> Standings:
    today = now.astimezone(TIMEZONE).date()
    week, month = week_of(today), month_of(today)
    last_week, last_month = week_of(week.start - timedelta(days=1)), month_of(month.start - timedelta(days=1))
    never = datetime.min.replace(tzinfo=TIMEZONE)

    def kid_points(kid: Kid, period: Period) -> KidPoints:
        points, goal = points_in(entries, period, kid.name), in_force(kid.weekly_goals, period.start)
        return KidPoints(name=kid.name, points=points, goal=goal, reached=reached(points, goal))

    def family_points(period: Period) -> Month:
        points, goal = points_in(entries, period), in_force(catalogue.family_monthly_goals, period.start)
        return Month(start=period.start, end=period.end, points=points, goal=goal, reached=reached(points, goal))

    def last_entry(kid: Kid) -> Entry | None:
        return next((e for e in reversed(entries) if e.kid == kid.name), None)

    def chore_name(entry: Entry) -> str:
        return catalogue.chore_or_other(entry.chore).name

    def standing(kid: Kid) -> KidStanding:
        entry = last_entry(kid)
        last = (
            LastEntry(chore=chore_name(entry), points=entry.points, at=entry.created_at.astimezone(TIMEZONE))
            if entry
            else None
        )
        return KidStanding(**kid_points(kid, week).model_dump(), last_entry=last)

    def suggestion(kid: Kid) -> str | None:
        """The chore she is old enough for and did longest ago (never first), and nobody did today; ties in catalogue
        order."""
        done_today = {e.chore for e in entries if local_day(e) == today}
        last_done = {e.chore: e.created_at for e in entries if e.kid == kid.name}
        age = kid.age_on(today)
        suitable = [c for c in catalogue.chores if c.old_enough_for(age) and c.id not in done_today]
        chore = min(suitable, key=lambda c: last_done.get(c.id, never), default=None)
        return chore.name if chore else None

    this_week = [(kid, standing(kid)) for kid in kids.oldest_first]

    def whos_next() -> Next | None:
        """The lowest progress below her goal; ties to the oldest last entry (never first), then to the older girl, as
        min() keeps the first of equals and the girls are oldest first."""
        behind = [(kid, s) for kid, s in this_week if s.behind]
        if not behind:
            return None
        kid, _ = min(behind, key=lambda pair: pair[1].progress(never))
        return Next(kid=kid.name, chore=suggestion(kid))

    return Standings(
        week=week,
        month=family_points(month),
        last_week=ClosedWeek(
            start=last_week.start,
            end=last_week.end,
            total=points_in(entries, last_week),
            kids=[kid_points(kid, last_week) for kid in kids.oldest_first],
        ),
        last_month=family_points(last_month),
        next=whos_next(),
        kids=[s for _, s in this_week],
        recent=[
            RecentEntry(
                id=e.id,
                kid=e.kid,
                chore=chore_name(e),
                detail=e.detail,
                points=e.points,
                flagged=e.flagged,
                at=e.created_at.astimezone(TIMEZONE),
            )
            for e in entries
            if e.created_at >= now - RECENT
        ],
    )
