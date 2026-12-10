from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app


def test_the_app_starts_from_the_catalogue_kids_yaml_and_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    kids_yaml = tmp_path / "kids.yaml"
    kids_yaml.write_text("- name: Zosia\n  born: 2014-05-02\n  aliases: [Sosia]\n  weekly_goals: {2026-12-13: 40}\n")
    monkeypatch.setattr(settings, "kids_path", kids_yaml)
    monkeypatch.setattr(settings, "data_dir", tmp_path)

    with TestClient(app):  # runs the lifespan, which builds the tracker
        tracker = app.state.tracker

    assert tracker.kids.anonymise("sosia did it") == "Girl A did it"
    assert (tmp_path / "chores.db").exists()


def test_the_app_does_not_start_without_kids_yaml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "kids_path", tmp_path / "missing.yaml")

    with pytest.raises(FileNotFoundError), TestClient(app):
        pass
