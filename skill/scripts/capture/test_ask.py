"""ask.py: many questions to one walk. What each kind of question answers is tested in test_measure.py and test_over.py.

The camera is that of test_measure.py: the middle of the picture, pixel 199.5 149.5, shows a wall 3 m ahead, which in the house is x 10, y 29.84, z 5."""
import json

import numpy as np
import pytest

import ask
import made
import over
import roomcapture as rc
from place import FT, Place
from test_over import part

HOME = Place(0, [10, 20, 5], world="w-a")


@pytest.fixture
def walk():
    over.opened.cache_clear()
    return made.capture(*(made.still(id, boxes=[([-9, -9, -9], [9, 9, -3])]) for id in ("0001", "0002")))


def test_a_line_that_is_wrong_says_why_and_the_others_are_answered(walk, capsys):
    text = """# the switch and the door
switch: point 0001 199.5 149.5

no such photo: point 0009 10 10
too few: quad 0001 1 2 3
slow: walls OUT
place: point 0001 1 2 --place x.json
quote: crop 'a.jpg 0001 1 2 3 4
help: point --help
point 0002 199.5 149.5 239.5 149.5 --on y=29.84"""
    assert ask.ask(walk, text, HOME) == [4, 5, 6, 7, 8, 9]
    top, *said = capsys.readouterr().out.split("\n== ")
    assert top.startswith("feet") and len(said) == 8
    assert json.loads(said[0].splitlines()[1])["position"] == pytest.approx([10, 29.843, 5], abs=.002)
    for one, why in zip(said[1:7], ("no photo '0009'", "Y2", "begins with one of", "to ask itself", "No closing quotation", "asks nothing")):
        assert "IS NOT ANSWERED" in one and why in one
    assert said[7].startswith("line 10: point 0002") and "10.00    29.84     5.00" in said[7]


def test_what_fails_while_it_is_answered(walk, tmp_path, capsys):
    """a folder that is not there, and a box that holds no depth"""
    assert ask.ask(walk, f"crop {tmp_path}/none/a.jpg 0001 10 10 90 90\nbox 0001 10 10 12 12\npoint 0001 199.5 149.5", HOME) == [1, 2]
    crop, box, point = capsys.readouterr().out.split("\n== ")[1:]
    assert "LINE 1 IS NOT ANSWERED" in crop and "LINE 2 IS NOT ANSWERED: only 0 usable depth points" in box and '"position"' in point


def test_the_path_is_in_the_feet_of_the_house(capsys):
    """the camera of the walk stands where the phone began, and looks up the plan: 90 degrees"""
    s = made.capture(made.still(), **made.frames((1., np.eye(4), None)))
    assert not ask.ask(s, "path 1", HOME)
    assert capsys.readouterr().out.splitlines()[-1].split()[:5] == ["1.0", "10.00", "20.00", "5.00", "90"]


def test_a_point_says_where_it_is_and_what_of_the_model_is_there(walk, capsys, monkeypatch):
    """and the model is read once for all of them. A point on a known plane is asked without it"""
    read = []
    monkeypatch.setattr(over, "parts", lambda files: read.append(files) or [part("wall", 20 + 3 * FT, x1=30)])
    monkeypatch.setattr(over, "say_left_out", lambda *_: None)
    assert not ask.ask(walk, "a: point 0001 199.5 149.5\nb: point 0002 199.5 149.5\nc: point 0001 199.5 149.5 --on y=20", HOME, ["house.glb", "more.glb"])
    a, b, c = capsys.readouterr().out.split("\n== ")[1:]
    assert all('"position"' in one and "wall in main" in one and "the depth agrees" in one for one in (a, b)) and "where it meets" in c and "wall in main" not in c
    assert read == [("house.glb", "more.glb")]


def test_who_ends_the_program_ends_all_questions(walk, monkeypatch):
    monkeypatch.setattr(rc, "answer", lambda *_: rc.end(15, None))
    with pytest.raises(SystemExit) as e:
        ask.ask(walk, "point 0001 1 2\npoint 0001 1 2", HOME)
    assert e.value.code == 143


def test_nothing_asked(walk):
    with pytest.raises(SystemExit, match="no question"):
        ask.ask(walk, "\n# only a note\n", HOME)


def test_the_command_passes_all_on(walk, tmp_path, monkeypatch, capsys):
    """with files, as this is about the command line: the questions, the place and the model"""
    (tmp_path / "q.txt").write_text("a: point 0001 199.5 149.5\nb: box 0001")
    (tmp_path / "place.json").write_text(json.dumps(dict(frame_x=10, frame_y=20, frame_z=5, frame_rotation=0)))
    monkeypatch.setattr(rc, "Session", lambda path: walk)
    monkeypatch.setattr(over, "parts", lambda files: [part(files[0], 20 + 3 * FT, x1=30)])
    monkeypatch.setattr(over, "say_left_out", lambda *_: None)
    with pytest.raises(SystemExit, match=r"not answered: line 2 of .*q\.txt"):
        rc.main(["ask", "made-up.zip", str(tmp_path / "q.txt"), "--place", str(tmp_path / "place.json"), "--model", "house.glb"])
    said = capsys.readouterr().out
    assert "[10.0, 29.843, 5.0]" in said and "house.glb in main" in said
