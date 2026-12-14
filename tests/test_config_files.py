from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from app.catalogue import Catalogue, load_catalogue
from app.kids import load_kids


def test_a_catalogue_without_other_does_not_load():
    catalogue = yaml.safe_load(Path("config/catalogue.yaml").read_text())
    catalogue["chores"] = [chore for chore in catalogue["chores"] if chore["id"] != "other"]

    with pytest.raises(ValidationError, match="other"):
        Catalogue.model_validate(catalogue)


def test_the_shipped_catalogue_loads():
    assert load_catalogue(Path("config/catalogue.yaml")).chore_or_other("no_such_chore").id == "other"


def test_an_empty_kids_yaml_does_not_load(tmp_path: Path):
    kids_yaml = tmp_path / "kids.yaml"
    kids_yaml.write_text("[]\n")

    with pytest.raises(ValueError, match="no girls"):
        load_kids(kids_yaml)
