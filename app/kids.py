import re
from datetime import date
from pathlib import Path
from string import ascii_uppercase

import yaml
from pydantic import BaseModel, PositiveInt, TypeAdapter


class Kid(BaseModel):
    name: str
    born: date
    aliases: list[str] = []  # nicknames, and the spellings Alexa produces for her name
    weekly_goals: dict[date, PositiveInt | None]  # from the week starting on or after each date; None: a week off

    def age_on(self, day: date) -> int:
        return day.year - self.born.year - ((day.month, day.day) < (self.born.month, self.born.day))


class Kids:
    """The girls' names, and the "Girl A/B/C" placeholders that stand for them in text sent to the LLM."""

    def __init__(self, kids: list[Kid]):
        self.oldest_first = sorted(kids, key=lambda kid: kid.born)
        self.name_by_placeholder = {
            f"Girl {letter}": kid.name for letter, kid in zip(ascii_uppercase, self.oldest_first)
        }
        placeholder_by_name = {name: placeholder for placeholder, name in self.name_by_placeholder.items()}
        self.placeholder_by_spoken = {
            spoken.lower(): placeholder_by_name[kid.name] for kid in kids for spoken in [kid.name, *kid.aliases]
        }
        longest_first = sorted(self.placeholder_by_spoken, key=len, reverse=True)
        self.placeholder_pattern = re.compile(r"\b(?:" + "|".join(self.name_by_placeholder) + r")\b")
        self.spoken_names = re.compile(r"\b(?:" + "|".join(map(re.escape, longest_first)) + r")\b", re.IGNORECASE)

    @property
    def placeholders(self) -> list[str]:
        return list(self.name_by_placeholder)

    def anonymise(self, text: str) -> str:
        return self.spoken_names.sub(lambda match: self.placeholder_by_spoken[match.group().lower()], text)

    def restore_names(self, text: str) -> str:
        return self.placeholder_pattern.sub(lambda match: self.name_by_placeholder[match.group()], text)

    def name_of(self, placeholder: str) -> str | None:
        return self.name_by_placeholder.get(placeholder)

    def find(self, spoken: str) -> str | None:
        placeholder = self.placeholder_by_spoken.get(spoken.strip().lower())
        return self.name_of(placeholder) if placeholder else None


def load_kids(path: Path) -> Kids:
    kids = TypeAdapter(list[Kid]).validate_python(yaml.safe_load(path.read_text()))
    if not kids:
        raise ValueError(f"{path} lists no girls")
    return Kids(kids)
