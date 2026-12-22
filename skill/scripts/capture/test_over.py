"""over.py: what of the model is behind a pixel, and which layer of the house was not given. The models are made by hand; that glb.py reads files is tested in ../model."""
import os

import numpy as np
import pytest

import made
import over
from place import FT, Place

HOME = Place(0, [0, 0, 0])


def part(name, y, x0=-9, x1=9):
    """an upright piece of the model at y feet up the plan"""
    a, b, c, d = [x0, y, -9], [x1, y, -9], [x1, y, 9], [x0, y, 9]
    return dict(name=name, chain=["house", "main", name], tris=np.array([[a, b, c], [a, c, d]], float))


def test_what_is_behind_a_pixel_the_nearest_first():
    model, t = [part("wall", 10), part("post", 6, 0, 9), part("behind me", -5)], made.capture(made.still()).stills["0001"]
    right, left = (over.behind(model, over.sides(model), HOME, t, x, 149.5) for x in (229.5, 169.5))
    assert [p["name"] for _, p, _ in right] == ["post", "wall"] and [p["name"] for _, p, _ in left] == ["wall"]
    assert np.allclose(left[0][2], [-1, 10, 0]) and left[0][0] == pytest.approx(np.hypot(1, 10))

    twice = [dict(part("box", 10), tris=np.concatenate([part("", 10)["tris"], part("", 7)["tris"]]))]
    assert [round(far, 1) for far, _, _ in over.behind(twice, over.sides(twice), HOME, t, 199.5, 149.5)] == [7.0]      # its near side


@pytest.fixture(autouse=True)
def read_anew():
    over.opened.cache_clear()


def test_it_says_whether_the_depth_agrees(monkeypatch, capsys):
    s = made.capture(made.still(boxes=[([-9, -9, -9], [9, 9, -10 / FT])]))
    for model, says in (([part("wall", 10)], "the depth agrees\n"), ([part("wall", 12)], "THE DEPTH IS 24 in NEARER than wall"), ([part("glass", 6), part("wall", 10)], "the depth agrees with wall"), ([part("wall", -3)], "the model has nothing there")):
        monkeypatch.setattr(over, "parts", lambda files: model)
        monkeypatch.setattr(over, "say_left_out", lambda *_: None)
        over.opened.cache_clear()
        over.say_behind(s, [("0001", 199.5, 149.5)], HOME, ["house.glb"])
        assert says in capsys.readouterr().out


def test_a_part_that_the_photo_has_elsewhere():
    t = made.capture(made.still(boxes=[([-9, -9, -9], [9, 9, -3])])).stills["0001"]
    here, away = np.zeros((300, 400), int), np.full((300, 400), 3 * FT + .05)
    assert over.differs([part("wall", 0)], t, here, away) == []
    here[:, 200:], away[:, 200:] = 1, 2 * FT
    (share, by, p), = over.differs([part("wall", 0), part("post", 0)], t, here, away)
    assert p["name"] == "post" and by == pytest.approx(FT, abs=.01) and share == pytest.approx(.5, abs=.02)


@pytest.fixture
def models(tmp_path, monkeypatch):
    """Files whose words are the names of the parts, as those are all that counts here"""
    def read(f):
        with open(f) as text:
            return [dict(name=n, tris=[0]) for n in text.read().split()]
    monkeypatch.setattr(over.glb, "read", read)
    for name, parts in (("house.glb", "walls floor roof"), ("older.glb", "walls floor"), ("furnishings.glb", "table chair floor_x")):
        (tmp_path / name).write_text(parts)
    return lambda *names: [os.path.join(tmp_path, n) for n in names]


def test_a_layer_that_lies_beside_the_model_is_named(models):
    one, two = models("house.glb"), models("house.glb", "furnishings.glb")
    assert over.left_out(one, over.parts(one)) == models("furnishings.glb") and over.left_out(two, over.parts(two)) == []


def test_a_model_that_is_not_there(models):
    with pytest.raises(SystemExit, match="there is no file"):
        over.parts(models("none.glb"))


@pytest.mark.parametrize("photo", [dict(), made.LARGE])
def test_the_models_edges_are_where_the_photo_has_them(photo):
    """with the rasterizer of the 3D pictures, which a compiler makes: a post of 1 ft, 6 ft away, stands before a wall"""
    look = pytest.importorskip("look")
    model = [dict(part("wall", 10, -20, 20), alpha=1., rgb=(1, 1, 1)), dict(part("post", 6, 0, 1), alpha=1., rgb=(1, 0, 0))]
    cam = made.capture(made.still(**photo)).stills["0001"].cam
    of, away, picture, line = over.view(look.rasterizer(), model, HOME, cam)
    row, slope = of.shape[0] // 2, .5 if photo else .75                     # what the lens is long, in widths of the picture
    left, right = (of.shape[1] * (.5 + slope * x / 6) for x in (0, 1))
    assert np.allclose(np.flatnonzero(line[row]), [left, right], atol=1.5) and set(of[row]) == {0, 1}
    mid = int((left + right) / 2)
    assert of[row, mid] == 1 and away[row, mid] == pytest.approx(6, abs=.01) and away[row, 5] == pytest.approx(10, abs=.01) and picture.getpixel((mid, row))[1] < 60


@pytest.mark.parametrize("photo, long", [(dict(), 1.), (made.LARGE, 2 / 3)])
def test_the_model_is_as_high_in_the_picture_as_it_stands(photo, long):
    """A wall 10 ft ahead, from 3 ft under the camera to 2 over it. long: what the lens is, in heights of the picture"""
    look = pytest.importorskip("look")
    wall = part("wall", 10, -20, 20)
    wall["tris"][..., 2] = np.where(wall["tris"][..., 2] > 0, 2, -3)
    of, *_ = over.view(look.rasterizer(), [dict(wall, alpha=1., rgb=(1, 1, 1))], HOME, made.capture(made.still(**photo)).stills["0001"].cam)
    rows = np.flatnonzero(of[:, of.shape[1] // 2] == 0)
    assert [rows[0], rows[-1]] == pytest.approx([of.shape[0] * (.5 - long * .2), of.shape[0] * (.5 + long * .3)], abs=1.5)


def test_over_needs_the_walks_place(tmp_path):
    for place, words, why in ((None, ["house.glb", "0001"], "needs the walk's place"), (Place(0, [0, 0, 0], "z"), ["house.glb", "0001"], "needs the walk's place"), (HOME, ["house.glb"], "takes the model")):
        with pytest.raises(SystemExit, match=why):
            over.over(made.capture(), str(tmp_path / "o.jpg"), words, place)


def test_the_sheet_and_what_is_said_of_each_photo(monkeypatch, tmp_path, capsys):
    """a file, as it is only written"""
    s = made.capture(made.still(boxes=[([-9, -9, -9], [9, 9, -5 / FT])], picture=np.full((300, 400, 3), 90)))
    monkeypatch.setattr(over, "parts", lambda files: [dict(part("wall", 10), alpha=1., rgb=(1, 1, 1))])
    monkeypatch.setattr(over, "say_left_out", lambda *_: None)
    over.over(s, str(tmp_path / "o.jpg"), ["house.glb", "0001"], HOME)
    said = capsys.readouterr().out
    assert "its depth is not where the model has" in said and "wall in main: 5.0 ft NEARER" in said and (tmp_path / "o.jpg").stat().st_size
