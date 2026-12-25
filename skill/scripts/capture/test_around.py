"""around.py: the pictures of the video that show what lies just outside a photo."""
import types

import numpy as np
import pytest

import around
import fusion
import made

ROOM = [([-1, -1, -1], [5, 0, 6]), ([-1, 2.5, -1], [5, 3, 6]), ([-1, -1, -1], [0, 3, 6]), ([4, -1, -1], [5, 3, 6]), ([-1, -1, -1], [5, 3, 0]), ([-1, -1, 5], [5, 3, 6])]      # 4 x 5 m and 2.5 m high, seen from inside
EYE = np.array([2, 1.4, 2.5])
WIDE = dict(K=[[80., 0, 79.5], [0, 80., 59.5], [0, 0, 1]], size=(160, 120), grid=(80, 60))      # 90 degrees across, 74 up and down


def facing(right):
    """The pose of one who stands in the middle of the room and has turned so many degrees to the right"""
    a = np.radians(right)
    return made.look(EYE, EYE + [np.sin(a), 0, -np.cos(a)])


def walk(turns, photo=2., hold=0):
    """Two pictures a second, turned so far each, and a photo straight ahead"""
    return made.capture(made.still(T=facing(0), t=photo, hold=hold, **WIDE), **made.frames(*((i / 2, facing(a), ROOM) for i, a in enumerate(turns)), video=True, **WIDE))


def test_smear_by_hand():
    """A quarter of a second with 9 degrees of turning and .1 m of walking, 2 m from the wall; .01 s of light; a focal length of 100 pixels: (.157 + .05) * 4 * .01 * 100"""
    a, b = dict(t=1., T=facing(0)), dict(t=1.25, T=facing(9))
    b["T"][0, 3] += .1
    assert around.smear(a, b, types.SimpleNamespace(K=np.diag([100, 100, 1])), 2, .01) == pytest.approx(.828, abs=.001)
    assert around.smear(a, a, None, 2, .01) == 0


@pytest.mark.parametrize("right, down, words", [(1, 0, "to the right"), (0, -1, "above"), (-.7, .7, "below and to the left"), (.98, .2, "to the right")])
def test_sides(right, down, words):
    assert around.side(right, down) == words


def test_what_is_said_of_the_time():
    assert [around.when(s) for s in (-1.8, 0, .4)] == ["1.8 s before the photo", "at the same moment", "0.4 s after the photo"]
    assert around.left_out([-3.2, -3.1, 1., -3.0]).endswith(": -3.2 to -3.0 s, +1.0 s") and around.left_out([]) == ""


def test_moments_near_the_photo_alone():
    """From 0 to 12 s, the photo at 6: those from 1 to 11 s. One has no picture, one was not tracked"""
    s = walk([0] * 25, photo=6.)
    st = fusion.Stream(s)
    del st.rows[4]["video"]
    st.rows[5]["tracking"] = "limited"
    assert [r["t"] for r, *_ in around.moments(st, s.stills["0001"])] == [1, 1.5, *np.arange(3, 11.1, .5)]


def test_no_more_depth_is_read_than_is_looked_at(monkeypatch):
    """A file that says 6001 depth maps in the ten seconds, all the same one: 200 are read, from the first to the last"""
    s = walk([0] * 11)
    st = fusion.Stream(s)
    st.rows = [{**st.rows[0], "t": k / 600, "pts": k} for k in range(6001)]
    read, real = [], s.part
    s.part = lambda *a: read.append(a) or real(*a)
    s.stills["0001"].t = 5.
    got = around.moments(st, s.stills["0001"])
    assert len(read) == len(got) == 200 and (got[0][0]["t"], got[-1][0]["t"]) == (0, 10)


@pytest.mark.skipif(not getattr(fusion.house_capture, "around", None), reason="the compiled module is not there, or is old")
@pytest.mark.parametrize("hold, words", [(0, ["to the right", "to the left"]), (90, ["below", "above"])])
def test_one_to_each_side(monkeypatch, hold, words):
    """The photo is at 2 s, straight ahead. At 0 s the phone looked 50 degrees to the left, at 4 s as far to the right, and turned slower there, so that one is sharper and comes first. Held upright, a photo stored on its side has its right below"""
    asked = {}

    def save(s, out, times, window, stream, photos):
        asked["times"] = times
        return [dict(file=f"{t}.jpg", t=t) for t in times]
    monkeypatch.setattr(fusion, "save_frames", save)
    s = walk([-50, -30, -10, 0, 0, 0, 10, 35, 50], hold=hold)
    got, moved = around.around(s, s.stills["0001"], "nowhere")
    assert asked["times"] == [4, 0] and [m["side"] for m in got] == words and [m["seconds"] for m in got] == [2, -2] and moved == []


@pytest.mark.skipif(not getattr(fusion.house_capture, "around", None), reason="the compiled module is not there, or is old")
def test_a_picture_that_does_not_come(monkeypatch, tmp_path):
    """The video is there and gives nothing: no photo is shown in its place"""
    s = walk([-50, -30, -10, 0, 0, 0, 10, 35, 50])
    s.problems.append("missing audio.m4a")
    monkeypatch.setattr(fusion.Stream, "pictures", lambda *a, **k: iter(s.problems.append("ffmpeg ended with 1") or ()))
    with pytest.raises(SystemExit, match="2 of the 2 pictures around photo 0001 cannot be taken out of the video: ffmpeg ended with 1$"):
        around.around(s, s.stills["0001"], str(tmp_path))


def test_without_the_package(monkeypatch):
    monkeypatch.setattr(fusion, "house_capture", types.SimpleNamespace(look_through=None))
    with pytest.raises(SystemExit, match="house_capture, 0.4.0"):
        around.around(None, None, None)
