"""What Alexa says about the standings: built from templates, never by the LLM (plan: Goals)."""

import math
from datetime import date

from app.standings import KidPoints, Month, Standings


def whole(points: float) -> int:
    """Rounded down, so 19.5 of 20 is never heard as 20 without "goal reached"."""
    return math.floor(points)


def points(number: float) -> str:
    return f"{whole(number)} point{'' if whole(number) == 1 else 's'}"


def names(kids: list[str]) -> str:
    return kids[0] if len(kids) == 1 else f"{', '.join(kids[:-1])} and {kids[-1]}"


def has(kid: KidPoints) -> str:
    if kid.goal is None:
        return f"{kid.name} has {points(kid.points)}."
    return f"{kid.name} has {whole(kid.points)} of {kid.goal}{', goal reached!' if kid.reached else '.'}"


def week_verdict(kids: list[KidPoints]) -> str:
    judged = [kid for kid in kids if kid.goal is not None]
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


def standings_speech(standings: Standings, today: date) -> str:
    """On the first day of the week, the rewards are talked over: last week's verdict comes first, and last month's
    when the month ended during that week."""
    parts = []
    if today == standings.week.start:
        parts.append(week_verdict(standings.last_week.kids))
        if standings.last_month.end >= standings.last_week.start:
            parts.append(month_verdict(standings.last_month))
    parts.extend(has(kid) for kid in standings.kids)
    month = standings.month
    family = points(month.points) if month.goal is None else f"{whole(month.points)} of {month.goal}"
    parts.append(f"The family has {family} this month.")
    if standings.next:
        chore = standings.next.chore
        parts.append(f"Next up: {standings.next.kid}{f', {chore[0].lower()}{chore[1:]}' if chore else ''}.")
    elif all(kid.reached for kid in standings.kids):
        parts.append("You've all reached your goals!")
    return " ".join(part for part in parts if part)
