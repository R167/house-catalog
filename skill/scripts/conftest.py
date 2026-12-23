import pytest


@pytest.fixture(autouse=True)
def nothing_shared(tmp_path_factory, monkeypatch):
    """no test reads or writes the folder that this user's agents share"""
    monkeypatch.setenv("HOUSE_CAPTURE_CACHE", str(tmp_path_factory.mktemp("shared") / "house-capture"))
