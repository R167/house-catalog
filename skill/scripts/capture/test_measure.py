"""measure.py: what is measured in the feet of a house, across photos and in pictures of the video.

The camera stands at the origin, 5 ft up, and looks along -z at a wall 3 m ahead. In the house that is up the plan: a point x, y, z of the capture is at 10 + x, 20 - z, 5 + y, in feet."""
import json
import re

import numpy as np
import pytest
from PIL import Image

import fusion
import made
import measure
import roomcapture as rc
from place import FT, Place

HOME = Place(0, [10, 20, 5], world="w-a")
WALL = [-9, -1.5, -9], [9, 9, -3]
FLOOR = [-9, -3, -9], [9, -1.5, 9]
AHEAD = 20 + 3 * FT                                                        # where the wall is, along y


def shot(id="0001", T=np.eye(4), boxes=(WALL, FLOOR), **more):
    return made.still(id, T=T, boxes=boxes, **more)


def rows(said):
    """The points that point prints, one for each line with a pixel; with a photo's number before it or not"""
    return [[float(v) for v in re.sub(r"^\d{4} ", "", line).split()[2:5]] for line in said.splitlines() if re.match(r"(\d{4} )? *\d+\.\d +\d+\.\d ", line)]


# ---- units and planes

def test_an_answer_in_the_feet_of_the_house():
    r = measure.in_house(dict(position=np.array([0, 0, -3.]), normal=np.array([0, 0, 1.]), distance=3., stands_on_floor=True, floor=dict(number=2, others=[1.5]), walls=[dict(distance=1., normal=[0, 0, 1])]), HOME)
    assert np.allclose(r["position"], [10, AHEAD, 5]) and np.allclose(r["normal"], [0, -1, 0]) and r["distance"] == pytest.approx(3 * FT)
    assert r["walls"][0]["distance"] == pytest.approx(FT) and np.allclose(r["walls"][0]["normal"], [0, -1, 0])
    assert r["stands_on_floor"] is True and r["floor"]["number"] == 2 and r["units"].startswith("feet")
    assert measure.in_house(dict(distance=3.), None) == dict(distance=3.)


@pytest.mark.parametrize("word, n, at", [("y=20", [0, 1, 0], 20), ("z=-.5", [0, 0, 1], -.5), ("10,20,13,24", [-.8, .6, 0], 4), ("-3,2,5,2", [0, 1, 0], 2)])
def test_a_plane_in_the_words_of_on(word, n, at):
    got, far, _ = measure.plane(word, None, None, measure.Axes(HOME))
    assert np.allclose(got, n) and far == pytest.approx(at)


def test_a_wall_through_two_points_of_the_captures_own_plan():
    n, far, _ = measure.plane("1,-3,2,-3", None, None, measure.Axes(None))
    assert np.allclose(n, [0, 0, 1]) and far == -3


@pytest.mark.parametrize("word", ["w=3", "1,2,1,2", "1,2,3", "nan,1,2,3", "z=", ""])
def test_a_plane_that_is_none(word):
    with pytest.raises(SystemExit, match="two points of the plan"):
        measure.plane(word, None, None, measure.Axes(HOME))


# ---- point

CORNERS = [("0001", 169.5, 99.5), ("0001", 229.5, 99.5), ("0001", 229.5, 199.5)]      # .6 m across and 1 m down, on the wall
THERE = [[10 - .3 * FT, AHEAD, 5 + .5 * FT], [10 + .3 * FT, AHEAD, 5 + .5 * FT], [10 + .3 * FT, AHEAD, 5 - .5 * FT]]


@pytest.mark.parametrize("on", [f"y={AHEAD}", f"1,{AHEAD},9,{AHEAD}", "depth", None])
def test_pixels_on_a_wall_and_how_far_apart(capsys, on):
    measure.points(made.capture(shot()), CORNERS, HOME, on)
    said = capsys.readouterr().out
    assert np.allclose(rows(said), THERE, atol=.02) and "THE DEPTH IS" not in said and "SPREADS" not in said
    assert [round(float(v), 1) for v in re.findall(r"(\d+\.\d\d) ft", said)] == [2.0, 3.3]


def test_on_depth_says_which_way_the_wall_runs(capsys):
    turned = Place(np.radians(24), [10, 20, 5])
    measure.points(made.capture(shot()), CORNERS, turned, "depth")
    said = capsys.readouterr().out
    assert "its wall runs 24.0 degrees from x" in said
    assert np.allclose(rows(said), turned.points([[-.3, .5, -3], [.3, .5, -3], [.3, -.5, -3]]), atol=.02)


def test_a_plane_that_is_not_there_is_said_to_be_wrong(capsys):
    measure.points(made.capture(shot()), CORNERS[:1], HOME, f"y={AHEAD + 2}")
    assert "in NEARER" in capsys.readouterr().out
    measure.points(made.capture(shot()), CORNERS[:1], HOME, "y=9")
    assert "it looks away from it" in capsys.readouterr().out


def test_an_edge_is_said_to_be_one(capsys):
    """the end of a board that is 13 cm before the wall, of which the phone was sure"""
    files = shot(boxes=[WALL, ([0, -9, -9], [9, 9, -2.87])])
    s = made.capture(files | {"stills/0001.conf": bytes([2]) * 128 * 96})
    measure.points(s, [("0001", 199.5, 149.5)], HOME, None)
    assert "SPREADS" in capsys.readouterr().out


SIDE = made.look((2, 0, -.5), (0, 0, -3))                                   # a second photo, from the right


def pixel(T, p):
    """of a point of the house, in a photo of that camera"""
    return tuple(float(v) for v in rc.Camera(made.LENS, T, 400, 300).project(HOME.back(p))[:2])


def test_points_of_several_photos_in_one_call(capsys):
    a, b = THERE[0], THERE[1]
    measure.points(made.capture(shot(), shot("0002", SIDE)), [("0001", *pixel(np.eye(4), a)), ("0002", *pixel(SIDE, b)), ("0001", *pixel(np.eye(4), b))], HOME, None)
    said = capsys.readouterr().out
    assert np.allclose(rows(said), [a, b, b], atol=.03) and [line[:4] for line in said.splitlines()[2:]] == ["0001", "0002", "0001"]


def test_the_words_of_a_file_of_points(tmp_path):
    (tmp_path / "points.txt").write_text("0001 3 4\n0002 5.5 6\n")
    assert rc.listed(str(tmp_path / "points.txt")) == ["0001", "3", "4", "0002", "5.5", "6"]


def test_one_point_that_two_photos_show(capsys):
    s, p = made.capture(shot(), shot("0002", SIDE)), [10.5, AHEAD - 1, 5.8]      # it hangs in the air: no depth is asked
    one, other = ("0001", *pixel(np.eye(4), p)), ("0002", *pixel(SIDE, p))
    measure.join(s, [one, other], HOME)
    said = capsys.readouterr().out
    assert np.allclose([float(v) for v in re.search(r"the point: +(\S+) +(\S+) +(\S+)", said).groups()], p, atol=.006)
    assert said.count("misses it by 0.0 in") == 2 and "pass each other at 0.0 in" in said
    measure.join(s, [one, (other[0], other[1], other[2] + 20)], HOME)
    said = capsys.readouterr().out
    assert min(float(m) for m in re.findall(r"misses it by (\S+) in", said)) > 1 and float(re.search(r"pass each other at (\S+) in", said)[1]) > 2


def test_photos_that_look_from_one_place_are_too_few(capsys):
    measure.join(made.capture(shot(), shot("0002", made.look((.1, 0, 0), (.1, 0, -1)))), [("0001", 200, 150), ("0002", 190, 150)], HOME)
    assert "TOO FEW" in capsys.readouterr().out


def test_photos_of_worlds_that_are_not_joined():
    s = made.capture(shot(), shot("0002", world="w-b"))
    for seen, place in (([("0002", 9, 9)], HOME), ([("0001", 9, 9), ("0002", 9, 9)], None)):
        with pytest.raises(SystemExit, match="not joined"):
            measure.pictures(s, seen, place)


# ---- crop

def stripes():
    """a photo of 400 x 300, its left half blue"""
    im = np.full((300, 400, 3), 200, "u1")
    im[:, :200] = 40, 60, 220
    return im


def test_a_small_part_is_made_large_and_has_lines_with_its_pixels():
    s = made.capture(made.still(picture=stripes()))
    t = s.stills["0001"]
    im, lines = (measure.cut(t, (180, 100, 220, 130), grid, t.photo()) for grid in (False, True))
    assert im.size == (900, 675) and im.getpixel((100, 300))[2] > im.getpixel((100, 300))[0] + 60 and abs(im.getpixel((800, 300))[2] - im.getpixel((800, 300))[0]) < 20
    yellow = lambda im: ((np.asarray(im).astype(int) @ [1, 1, -2]) > 200)
    down, across = (np.flatnonzero(yellow(lines).mean(k) > .9) for k in (0, 1))
    assert not yellow(im).any() and np.allclose(down, np.arange(8) * 112.5, atol=1) and np.allclose(across, np.arange(6) * 112.5, atol=1)      # each 5 pixels, from 180 and from 100
    assert max(measure.cut(t, (0, 0, 400, 300), False, t.photo(), 200).size) == 200


@pytest.mark.parametrize("words, why", [(["0001", "5000", "0", "6000", "9"], "is no box"), (["0001", "5"], "ID X0 Y0 X1 Y1"), (["0001", "1", "2", "3", "x"], "a crop is"), (["t0001.000.jpg", "1", "2", "3", "4"], "frames.json")])
def test_a_crop_that_is_none(words, why, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match=why):
        measure.crop(made.capture(made.still(picture=stripes())), "out.jpg", words, False)


def test_seven_crops_go_on_two_sheets(tmp_path, capsys):
    """files, as they are only written"""
    s, one = made.capture(made.still(picture=stripes())), ["0001", "100", "100", "140", "140"]
    measure.crop(s, str(tmp_path / "one.jpg"), one, False)
    measure.crop(s, str(tmp_path / "many.jpg"), one * 7, False)
    assert Image.open(tmp_path / "one.jpg").size == (900, 900) and "many-2.jpg" in capsys.readouterr().out
    a, b = (Image.open(tmp_path / f).size for f in ("many.jpg", "many-2.jpg"))
    assert a[0] >= 1800 and max(*a, *b) <= 2000


# ---- who shows a point

def test_whether_a_camera_shows_a_point():
    cam, z = rc.Camera(made.LENS, np.eye(4), 400, 300), np.full((300, 400), 3.)
    assert measure.shows(cam, np.array([0, 0, -2.])) == pytest.approx((199.5, 149.5, 2., None))
    assert measure.shows(cam, np.array([0, 0, -3.]), z, cam)[3] == 0 and measure.shows(cam, np.array([0, 0, -4.]), z, cam)[3] == pytest.approx(1)
    assert measure.shows(cam, np.array([0, 0, -3.05]), z, cam)[3] == 0                     # as near as a depth is true
    for p in ([0, 0, 2.], [0, 0, -9.], [5, 0, -2.], [0, 0, -.1]):
        assert measure.shows(cam, np.array(p)) is None


def test_the_photos_that_show_a_point_best_first(tmp_path, capsys):
    far = made.look((0, 0, 1.5), (0, 0, -3))
    s = made.capture(*(shot(id, T, picture=stripes()) for id, T in (("0001", far), ("0002", np.eye(4)), ("0003", made.look((0, 0, 0), (0, 0, 9))))))
    measure.sees(s, str(tmp_path / "a"), THERE[0], HOME)
    lines = capsys.readouterr().out.splitlines()[2:]
    assert [line[:4] for line in lines[:2]] == ["0002", "0001"] and all("nothing before it" in line for line in lines[:2]) and not any("0003" in line for line in lines)
    assert [float(v) for v in lines[0].split()[1:3]] == pytest.approx([169.5, 99.5], abs=.6) and (tmp_path / "a" / "sheet.jpg").exists()
    measure.sees(s, str(tmp_path / "b"), [10, AHEAD + 3, 5], HOME)
    said = capsys.readouterr().out
    assert "SOMETHING IS 3.0 ft BEFORE IT" in said and "nothing before it" not in said
    measure.sees(s, str(tmp_path / "c"), [10, 20, 90], HOME)
    assert "no photo and no picture" in capsys.readouterr().out and not (tmp_path / "c").exists()


# ---- pictures of the video

def recorded():
    return {**made.frames(*[(t / 5, np.eye(4), [WALL, FLOOR]) for t in range(30)], video=True), "video/000.mov": b""}


def test_the_video_shows_it_too(monkeypatch):
    """one picture for each two seconds, the sharpest of the best"""
    s = made.capture(recorded())

    def pictures(self, rows, width=None):
        for r in rows:
            im = np.full((300, 400, 3), 120, "u1")
            im[::4] = 0 if r["t"] in (.4, 4.2) else 110
            yield r, im
    monkeypatch.setattr(fusion.Stream, "pictures", pictures)
    found = measure.film_of(s, np.array([0, 0, -3.]), "w-a", 12)
    assert len(found) == 3 and {t.t for _, t, _, _ in found} >= {.4, 4.2} and all(v[3] == 0 for _, _, v, _ in found)


@pytest.fixture
def written(tmp_path):
    """frames.json beside a picture, as `frames` leaves them"""
    m = dict(file="film/t0002.000.jpg", t=2., world="w-a", K=made.LENS, T=np.eye(4).tolist(), size=[400, 300], turned_cw_deg=90)
    (tmp_path / "frames.json").write_text(json.dumps([m]))
    return str(tmp_path / "t0002.000.jpg")


def test_a_picture_that_frames_wrote_is_measured_as_a_photo(written):
    t = measure.picture(made.capture(recorded()), written)
    x, y = t.to_view(169.5, 99.5)
    assert t.vw == 300 and t.point_at(x, y)["source"] == "depth" and np.allclose(HOME.points(t.point_at(x, y)["position"]), THERE[0], atol=.02)


def test_a_picture_of_another_capture(written, tmp_path):
    with pytest.raises(SystemExit, match="is of another capture"):
        measure.picture(made.capture(), written)
    with pytest.raises(SystemExit, match="is of another capture"):
        measure.picture(made.capture(**made.frames((0, np.eye(4), None), (1, np.eye(4), None))), written)
    with pytest.raises(SystemExit, match="is not in"):
        measure.picture(made.capture(), str(tmp_path / "t0009.000.jpg"))
