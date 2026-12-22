"""What look.py lists of the example house, and edits of it that build.py tries. `python -m pytest`, from skill/.

The example is built once for all of them, in a folder of its own: its files are what these functions read."""
import json
import pathlib
import shutil
import sys

import numpy as np
import pytest

import build
import limits
import look
import source

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[1]))
import plan

EXAMPLE = pathlib.Path(__file__).resolve().parents[2] / "example"


@pytest.fixture(scope="module")
def house(tmp_path_factory):
    folder = tmp_path_factory.mktemp("try") / "house"
    shutil.copytree(EXAMPLE, folder)
    build.make(folder, folder)
    return folder


# ---- names of levels, from somebody else's file: they become names of files

@pytest.mark.parametrize("name", ["../../over", "/tmp/over", "a/b", "-x", "", "main\n", "x" * 81, None, 3])
def test_a_name_that_leads_out_of_the_folder(name):
    with pytest.raises(SystemExit, match="no name for a level"):
        limits.level_name(name)


def test_all_that_make_files_ask_for_the_name(house, tmp_path, monkeypatch):
    doc = json.loads((house / "house.json").read_text())
    doc["places"][0]["level"] = "../over"
    (tmp_path / "other.json").write_text(json.dumps(doc))
    monkeypatch.setattr(sys, "argv", ["plan.py", str(tmp_path / "other.json"), str(tmp_path / "pictures")])
    text = (house / "house.toml").read_text()
    assert 'name = "main"' in text
    (tmp_path / "house.toml").write_text(text.replace('name = "main"', 'name = "../over"', 1))
    for ask in (plan.main, lambda: look.floors([dict(chain=["level_../over", "floor_x"], name="floor_x", tris=np.zeros((1, 3, 3)))]), lambda: build.House(tmp_path)):
        with pytest.raises(SystemExit, match="no name for a level"):
            ask()
    assert not (tmp_path / "pictures").exists()


# ---- look.py --list

@pytest.fixture
def listed(house, monkeypatch, capsys):
    """What the list says; it draws nothing, so it needs no compiler"""
    monkeypatch.setattr(look, "rasterizer", lambda: pytest.fail("a list needs no compiler"))

    def said(*words):
        monkeypatch.setattr(sys, "argv", ["look.py", str(house / "house.glb"), "--list", *words])
        look.main()
        return capsys.readouterr().out
    return said


def test_the_parts_by_name(listed):
    everything, named = listed(), listed("--name", "^ceil_")
    assert "walls_main_exterior" in everything and "feature_living-mantel" in everything and "ceil_main-hall" in named and "walls_" not in named


def test_a_wall_and_what_is_before_it_cut_at_a_box(listed):
    rows = {r.split()[0]: r.split()[1:7] for r in listed("--in=-1,2,14,14.5,1,2", "--name", "^walls_main|^ceil_|fireplace$").splitlines()[2:]}
    assert rows == {"walls_main_exterior": ["0.00", "0.50", "14.00", "14.50", "1.00", "2.00"], "feature_living-fireplace": ["0.50", "1.60", "14.00", "14.50", "1.00", "2.00"]}


def test_a_room(listed):
    out = listed("--room", "main-living-room")
    for line in ("outline, x,y in ft: 0.50,0.50 13.00,0.50 13.00,19.50 0.50,19.50", "ceiling: 8.30 ft over the floor (assumed)", "main-deck-door: door to ext-deck, x,y 4.00,19.75 to 7.00,19.75, 3.00 ft wide, z 0.00 to 6.70", "feature_living-mantel"):
        assert line in out
    assert "walls_" not in out and "sloped" in listed("--room", "upper-bedroom-left") and "ceiling: none" in listed("--room", "ext-deck")


@pytest.mark.parametrize("words, why", [(["--room", "attic"], "no room attic; there are main-living-room,"), (["--in", "1,2"], "six numbers"), (["--in", "2,1,0,1,0,1"], "smaller"), (["--name", "("], "regular expression"), (["--level", "main"], "draws nothing")])
def test_a_list_that_cannot_be(listed, words, why):
    with pytest.raises(SystemExit, match=why):
        listed(*words)


# ---- edits

MOVED = dict(file="house.toml", old="KN = 12.5 ", new="KN = 13.0 ")


def test_an_edit_is_tried_and_compared(house, tmp_path, capsys):
    """about a second: the example is built twice, before and after"""
    before = {p.name: p.read_bytes() for p in house.iterdir()}
    assert build.attempt(house, [MOVED], tmp_path / "moved")
    said = capsys.readouterr().out
    assert said.count("\nok ") == 4 and "floor_main-kitchen: 0.5000 ft apart" in said and "floor_main-hall:" not in said and "has the last word" not in said
    assert {p.name: p.read_bytes() for p in house.iterdir()} == before and "KN = 13.0 " in (tmp_path / "moved" / "house.toml").read_text()
    with pytest.raises(SystemExit, match="not empty"):
        build.attempt(house, [MOVED], tmp_path / "moved")


def test_an_edit_changes_its_place_and_nothing_else(tmp_path):
    (tmp_path / "house.toml").write_bytes(b"a = 1\r\nb = 2\n")
    source.edit(tmp_path, 1, "house.toml", "= 2", "= 3")
    assert (tmp_path / "house.toml").read_bytes() == b"a = 1\r\nb = 3\n"


@pytest.mark.parametrize("edit, why", [(("house.toml", "KN = 99", ""), "edit 2: house.toml does not have this text: 'KN = 99'"), (("house.toml", 'conf = "plan"', ""), "edit 2: house.toml has this text [0-9]+ times"), (("x.toml", "a", ""), "edit 2: there is no file 'x.toml'"),
                                       (("house.toml", "KN  =  12.5", ""), "with other spaces"), (("house.toml", "", "x"), "no text to replace")])
def test_an_edit_that_does_not_fit(tmp_path, edit, why):
    shutil.copy(EXAMPLE / "house.toml", tmp_path)
    with pytest.raises(SystemExit, match=why) as e:
        source.edit(tmp_path, 2, *edit)
    assert "\n" not in str(e.value) and (tmp_path / "house.toml").read_bytes() == (EXAMPLE / "house.toml").read_bytes()


@pytest.mark.parametrize("edits, why", [([MOVED, dict(old="a", new="")], "edit 2: give file, old and new"), ([dict(MOVED, old=3)], "edit 1: give"), ([dict(MOVED, old="")], "edit 1: give"), ([], "write a list"), (MOVED, "write a list")])
def test_a_file_of_edits_that_is_none(tmp_path, edits, why):
    (tmp_path / "edits.json").write_text(json.dumps(edits))
    with pytest.raises(SystemExit, match=why):
        build.edits_of(tmp_path / "edits.json")


def test_edits_that_cannot_be_built_leave_nothing(house, tmp_path):
    wrong = dict(file="house.toml", old='outline = [["KW", "S"], ["KE", "S"], ["KE", "KN"], ["KW", "KN"]]', new="outline = 5")
    with pytest.raises(SystemExit, match="main-kitchen: an outline is") as e:
        build.attempt(house, [MOVED, wrong], tmp_path / "refused")
    assert "\n" not in str(e.value) and not (tmp_path / "refused").exists()


def test_the_last_fit_has_the_last_word():
    """a house as outranked reads one: its numbers, and what of them the fit has changed"""
    class House:
        faces = {"KN": ("main", "y"), "S": ("main", "y")}

        def __init__(self, kn, fitted):
            self.doc, self.raw = dict(faces=dict(main=dict(y=dict(KN=kn, S=0.)))), dict(KN=fitted, S=0.)
    assert build.outranked(House(12.5, 12.6), House(13., 12.6)) == ["KN"]
    assert build.outranked(House(12.5, 12.5), House(13., 13.)) == [] == build.outranked(House(12.5, 12.6), House(12.5, 12.6))
    assert build.outranked(House(12.5, 13.), House(13., 13.)) == []           # the fit had that number already
