from app.kids import Kids
from tests.conftest import KIDS


def test_placeholders_go_by_age_oldest_first():
    kids = Kids(KIDS)

    assert [kids.name_of(placeholder) for placeholder in kids.placeholders] == ["Zosia", "Ania", "Kasia"]


def test_only_whole_words_are_swapped_longest_first():
    kids = Kids(KIDS)

    assert kids.anonymise("Zosienka and Zosia, not Anyalyse or Kashas") == "Girl A and Girl A, not Anyalyse or Kashas"
