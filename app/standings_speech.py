"""What Alexa says about the standings: built from templates, never by the LLM (plan: Goals)."""

import math
from datetime import datetime

from app.standings import TIMEZONE, KidPoints, Month, Standings, judged_kids


def whole(points: float) -> int:
    """Rounded down, so 19.5 of 20 is never heard as 20 without "goal reached"."""
    return math.floor(points)


def points_said(number: float) -> str:
    return f"{whole(number)} point{'' if whole(number) == 1 else 's'}"


def score(number: float, goal: int | None) -> str:
    """Points of her goal; points alone where no goal is in force."""
    return points_said(number) if goal is None else f"{whole(number)} of {goal}"


def names(kids: list[str]) -> str:
    return kids[0] if len(kids) == 1 else f"{', '.join(kids[:-1])} and {kids[-1]}"


def kid_sentence(kid: KidPoints) -> str:
    return f"{kid.name} has {score(kid.points, kid.goal)}{', goal reached!' if kid.reached else '.'}"


def week_verdict(kids: list[KidPoints]) -> str:
    judged = judged_kids(kids)
    if not judged:
        return ""
    reached = [kid.name for kid in judged if kid.reached]
    if len(reached) == len(judged):
        return "Last week you all reached your goals!"
    missed = " ".join(f"{kid.name} had {whole(kid.points)} of {kid.goal}." for kid in judged if not kid.reached)
    if not reached:
        return f"Last week: {missed}"
    return f"Last week {names(reached)} reached {'her goal' if len(reached) == 1 else 'their goals'}. {missed}"


def month_verdict(month: Month) -> str:
    if month.goal is None:
        return ""
    result = "Goal reached!" if month.reached else "Not this time."
    return f"In {month.start:%B} the family did {whole(month.points)} of {month.goal}. {result}"


def verdict(standings: Standings) -> str:
    """Last week's verdict, and last month's when the month ended during that week."""
    parts = [week_verdict(standings.last_week.kids)]
    if standings.last_month.end >= standings.last_week.start:
        parts.append(month_verdict(standings.last_month))
    return " ".join(part for part in parts if part)


class SpokenStandings(Standings):
    """/standings for Home Assistant: the numbers, and the sentences Alexa says, so the parents read what the girls
    hear rather than a second copy of these rules."""

    verdict: str  # as Alexa says it on Sunday; "" when there is nothing to judge
    next_up: str  # as Alexa ends the standings; "" when nobody is next and not all three reached their goals


def with_sentences(standings: Standings) -> SpokenStandings:
    return SpokenStandings(**dict(standings), verdict=verdict(standings), next_up=next_up(standings))


def rewards_day(standings: Standings, now: datetime) -> bool:
    """The first day of the week, when the rewards are talked over."""
    return now.astimezone(TIMEZONE).date() == standings.week.start


def standings_speech(standings: Standings, now: datetime) -> str:
    """On the first day of the week, the rewards are talked over: the verdict comes first."""
    parts = [verdict(standings)] if rewards_day(standings, now) else []
    parts.extend(kid_sentence(kid) for kid in standings.kids)
    parts.append(f"The family has {score(standings.month.points, standings.month.goal)} this month.")
    parts.append(next_up(standings))
    return " ".join(part for part in parts if part)


def next_up(standings: Standings) -> str:
    """Said by Alexa and shown on the screen."""
    if standings.next is None:
        return "You've all reached your goals!" if all(kid.reached for kid in standings.kids) else ""
    chore = standings.next.chore
    suggestion = f", {chore[0].lower()}{chore[1:]}" if chore else ""
    return f"Next up: {standings.next.kid}{suggestion}."
