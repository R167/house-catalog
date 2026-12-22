"""needs.py: the Python that a script runs in. Nothing is started: os.execv is a stand-in."""
import os

import pytest

import needs


def test_what_is_there_needs_nothing(monkeypatch):
    monkeypatch.setattr(needs.os, "execv", lambda *_: pytest.fail("started again"))
    needs.packages()


def test_without_an_environment_it_says_how_to_make_one(monkeypatch, tmp_path):
    monkeypatch.setattr(needs, "SKILL", str(tmp_path))
    with pytest.raises(SystemExit) as e:
        needs.packages("no_such_package")
    assert "no_such_package" in str(e.value) and f"-m venv '{tmp_path}/venv'" in str(e.value) and "requirements.txt" in str(e.value)


def test_with_one_it_starts_again_in_it(monkeypatch, tmp_path):
    """needs an empty file where that Python would be, as it looks whether there is one"""
    python = tmp_path / "venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("")
    began = []
    monkeypatch.setattr(needs, "SKILL", str(tmp_path))
    monkeypatch.setattr(needs.os, "execv", lambda *a: began.append(a))
    monkeypatch.setattr(needs.sys, "argv", ["roomcapture.py", "info", "walk.zip"])
    with pytest.raises(SystemExit):                                        # as the stand-in comes back
        needs.packages("no_such_package")
    (what, words), = began
    assert what == str(python) and words[:2] == [str(python), "-I"] and words[-3:] == ["roomcapture.py", "info", "walk.zip"]


def test_it_does_not_start_again_for_ever(monkeypatch, tmp_path):
    python = tmp_path / "venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("")
    monkeypatch.setattr(needs, "SKILL", str(tmp_path))
    monkeypatch.setattr(needs.sys, "prefix", os.path.join(tmp_path, "venv"))
    monkeypatch.setattr(needs.os, "execv", lambda *_: pytest.fail("started again"))
    with pytest.raises(SystemExit):
        needs.packages("no_such_package")
