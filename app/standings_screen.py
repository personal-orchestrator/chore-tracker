"""The Echo Show's standings screen (plan: Summary on the Echo Show): one APL document, filled from the standings."""

import json
from pathlib import Path
from typing import Any

from app.conversation import points_text
from app.standings import KidPoints, Month, Standings
from app.standings_speech import next_up, score

DOCUMENT = json.loads((Path(__file__).parent / "apl" / "standings.json").read_text())
LAST_ENTRIES = 3


def percent(number: float, goal: int | None) -> int | None:
    return None if goal is None else min(100, round(100 * number / goal))


def ticked(number: float, goal: int | None, reached: bool | None) -> str:
    return f"{score(number, goal)}{' ✓' if reached else ''}"


def kid_bar(kid: KidPoints) -> dict[str, Any]:
    return {
        "label": f"{kid.name}: {ticked(kid.points, kid.goal, kid.reached)}",
        "percent": percent(kid.points, kid.goal),
        "reached": bool(kid.reached),
    }


def month_bar(month: Month) -> dict[str, Any]:
    return {
        "label": f"Family, {month.start:%B}: {ticked(month.points, month.goal, month.reached)}",
        "percent": percent(month.points, month.goal),
        "reached": bool(month.reached),
    }


def verdicts(standings: Standings) -> list[str]:
    lines = []
    judged = [kid for kid in standings.last_week.kids if kid.goal is not None]
    if judged:
        lines.append(
            "Last week: " + "  ".join(f"{kid.name} {ticked(kid.points, kid.goal, kid.reached)}" for kid in judged)
        )
    month = standings.last_month
    if month.goal is not None:
        lines.append(f"{month.start:%B}: {ticked(month.points, month.goal, month.reached)}")
    return lines


def render(standings: Standings, highlighted_ids: list[int]) -> dict[str, Any]:
    """The RenderDocument directive; the entries of the report just made are highlighted."""
    entries = [
        {
            "text": f"{e.kid}: {e.chore}{f', {e.detail}' if e.detail else ''}, {points_text(e.points)}",
            "highlighted": e.id in highlighted_ids,
        }
        for e in reversed(standings.recent[-LAST_ENTRIES:])
    ]
    data = {
        "bars": [kid_bar(kid) for kid in standings.kids] + [month_bar(standings.month)],
        "verdicts": verdicts(standings),
        "entries": entries,
        "next": next_up(standings),
    }
    return {
        "type": "Alexa.Presentation.APL.RenderDocument",
        "token": "standings",
        "document": DOCUMENT,
        "datasources": {"standings": data},
    }
