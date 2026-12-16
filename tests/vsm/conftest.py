import pytest

from vsm_helpers import load_events


@pytest.fixture
def split_events() -> list:
    return load_events("split.jsonl")
