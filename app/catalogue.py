from pathlib import Path

import yaml
from pydantic import BaseModel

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


class Catalogue(BaseModel):
    chores: list[Chore]

    def chore_or_other(self, chore_id: str) -> Chore:
        by_id = {chore.id: chore for chore in self.chores}
        return by_id.get(chore_id) or by_id[OTHER]


def load_catalogue(path: Path) -> Catalogue:
    return Catalogue.model_validate(yaml.safe_load(path.read_text()))
