"""draw.py without a Chrome: what goes in from a zip, and what comes out for the catalog."""
import json
import zipfile

import pytest

import draw

NAME = "draft-abc1"


@pytest.fixture
def pack(tmp_path):
    def make(state="waiting"):
        with zipfile.ZipFile(tmp_path / "pack.zip", "w") as z:
            z.writestr("index.json", json.dumps([{"path": f"/api/v1/drafts/{NAME}", "query": "", "type": "application/json", "file": "1"}]))
            z.writestr("1", json.dumps({"drawn": {"state": state}}))
        return tmp_path / "pack.zip"

    return make


@pytest.fixture
def page(monkeypatch):
    """what the page does in place of Chrome"""
    def does(f):
        monkeypatch.setattr(draw, "draw", lambda door, *_: f(door))
        monkeypatch.setattr(draw, "find", lambda asked: asked)

    return does


def only(pack, tmp_path, name=NAME):
    draw.only_draw(pack, name, tmp_path / "out.json", "chrome", tmp_path, 1)
    return json.loads((tmp_path / "out.json").read_text())


def test_writes_what_the_catalog_takes(pack, page, tmp_path):
    def f(door):
        door.pictures["view-1"] = b"abc"
        door.drawn = {"state": "drawn"}

    page(f)
    assert only(pack(), tmp_path) == {"drawn": {"state": "drawn"}, "pictures": {"view-1": "YWJj"}}


def test_a_failure_is_written_and_said(pack, page, tmp_path):
    page(lambda door: setattr(door, "drawn", {"state": "failed", "problem": "no such view"}))
    with pytest.raises(draw.Wrong, match="no such view"):
        only(pack(), tmp_path)
    assert json.loads((tmp_path / "out.json").read_text())["drawn"]["state"] == "failed"


def test_what_the_zip_lacks_is_said_and_nothing_written(pack, page, tmp_path):
    page(lambda door: door.end("the page asked for /x"))
    with pytest.raises(draw.Wrong, match="asked for /x"):
        only(pack(), tmp_path)
    assert not (tmp_path / "out.json").exists()


def test_not_drawn_twice(pack, page, tmp_path, capsys):
    page(lambda door: pytest.fail("drawn again"))
    draw.only_draw(pack("drawn"), NAME, tmp_path / "out.json", "chrome", tmp_path, 1)
    assert "drawn before" in capsys.readouterr().out
    assert not (tmp_path / "out.json").exists()


@pytest.mark.parametrize("name, why", [("draft-other", "not that of"), ("../x", "not the name")])
def test_another_draft(pack, page, tmp_path, name, why):
    page(lambda door: pytest.fail("drawn"))
    with pytest.raises(draw.Wrong, match=why):
        only(pack(), tmp_path, name)


def test_a_broken_zip(page, tmp_path):
    page(lambda door: None)
    (tmp_path / "pack.zip").write_bytes(b"PK, but no zip")
    with pytest.raises(draw.Wrong, match="did not come whole"):
        only(tmp_path / "pack.zip", tmp_path)


@pytest.mark.parametrize("line", ["", "[]", '{"draft": "draft-a"}', '{"draft": 1, "url": "https://example.com", "pack": "p", "result": "r"}', '{"draft": "draft-a", "url": "http://example.com", "pack": "p", "result": "r"}'])
def test_input_that_house_draw_did_not_give(line, tmp_path):
    with pytest.raises(draw.Wrong, match="not what house_draw gave"):
        draw.fetch_draw_send(line, "chrome", tmp_path, 1)
