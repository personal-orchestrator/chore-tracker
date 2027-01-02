from datetime import date
from pathlib import Path

import yaml
from pydantic import BaseModel, PositiveInt, model_validator

OTHER = "other"


class Level(BaseModel):
    name: str
    points: int
    means: str


class Chore(BaseModel):
    id: str
    name: str
    means: str
    min_age: int | None
    points: int = 0  # for chores without levels; a chore with levels scores by its level
    levels: list[Level] = []
    follow_up: str | None = None

    def old_enough_for(self, age: int) -> bool:
        """Old enough to be suggested to her; min_age None: never suggested."""
        return self.min_age is not None and self.min_age <= age


class Catalogue(BaseModel):
    chores: list[Chore]
    family_monthly_goals: dict[date, PositiveInt]  # from the month starting on or after each date (plan: Goals)

    @model_validator(mode="after")
    def has_other(self) -> "Catalogue":
        if OTHER not in {chore.id for chore in self.chores}:
            raise ValueError(f"the catalogue needs the '{OTHER}' chore: reports that match nothing are stored as it")
        return self

    def find(self, chore_id: str) -> Chore | None:
        return next((chore for chore in self.chores if chore.id == chore_id), None)

    def chore_or_other(self, chore_id: str) -> Chore:
        by_id = {chore.id: chore for chore in self.chores}
        return by_id.get(chore_id) or by_id[OTHER]


def load_catalogue(path: Path) -> Catalogue:
    return Catalogue.model_validate(yaml.safe_load(path.read_text()))
