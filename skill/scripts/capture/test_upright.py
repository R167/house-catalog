"""upright.py: how far a scan leans, by pictures that are drawn here: dark bars on light ground, seen by a camera that is held in some way."""
import functools

import numpy as np
import pytest

import made
import upright

W, H, F = 320, 240, 200.


def picture(eye, to, lean=(0, 0), hold=0, askew=0.):
    """What a camera sees of bars 20 cm wide on the walls of a room of 6 x 6 m, and the camera as the phone has it. lean: what the phone took for upright is
    so far off along x and z for each metre up. askew: so far off are the bars themselves"""
    cam = made.rc.Camera([[F, 0, W / 2 - .5], [0, F, H / 2 - .5], [0, 0, 1]], made.look(eye, to, hold), W, H)
    y, x = np.mgrid[0:H, 0:W]
    d, e = cam.unproject(x, y, np.ones(x.shape)) - cam.origin, cam.origin
    d, e = (v - v[..., 1:2] * [lean[0], 0, lean[1]] for v in (d, e))        # in a room that stands upright
    with np.errstate(divide="ignore"):
        far = np.stack([(np.where(d[..., k] > 0, 3, -3) - e[k]) / d[..., k] for k in (0, 2)], -1)
    side = far.argmin(-1)
    p = e + far.min(-1)[..., None] * d
    along = np.where(side == 0, p[..., 2] - askew * p[..., 1], p[..., 0] - askew * p[..., 1])
    edge = abs((along + .3) % .6 - .3) - .1                                 # metres to the nearest edge of a bar
    grey = 120 + 80 * np.clip(edge * F / far.min(-1), -1, 1)
    return np.repeat(grey[..., None], 3, 2), cam


@functools.cache
def all_round(**more):
    return [picture((0, 1.4, 0), (np.sin(a), 1.4 - .3 * (i % 3), np.cos(a)), hold=90 * (i % 2), **more) for i, a in enumerate(np.linspace(0, 2 * np.pi, 12, endpoint=False))]


def test_a_scan_that_leans():
    lean, unsure = upright.leans([upright.edges(*p) for p in all_round(lean=(.012, -.005))])
    assert lean == pytest.approx([.012, -.005], abs=.0005) and np.sqrt(np.linalg.eigvalsh(unsure)).max() < upright.SURE


def test_a_scan_that_stands_upright():
    lean, _ = upright.leans([upright.edges(*p) for p in all_round()])
    assert lean == pytest.approx([0, 0], abs=.0005)


def test_an_edge_that_jumps_is_two():
    """3 columns to the side half-way, as from one board to the next"""
    r, c = np.mgrid[0:200, 0:100]
    row, column, lean, long = upright.lines(200. * (c > np.where(r < 100, 50, 53)))
    assert lean == pytest.approx([0, 0]) and long.tolist() == [100, 100] and row == pytest.approx([49.5, 149.5]) and np.ptp(column) == 3


def test_what_is_not_meant_to_be_upright_is_left_out():
    """a rail 1 in 8 off"""
    assert len(upright.edges(*picture((0, 1.4, 0), (0, 1.4, -1), askew=.125))) == 0 < len(upright.edges(*picture((0, 1.4, 0), (0, 1.4, -1))))


def test_some_edges_askew_do_not_turn_the_rest():
    """one picture in four, 2 in 100 off"""
    found = [upright.edges(*p) for p in all_round()]
    found[::4] = [upright.edges(*p) for p in all_round(askew=.03)[::4]]
    assert abs(upright.leans(found)[0]).max() < .003


def test_pictures_of_one_wall_leave_the_way_through_it_unsure():
    """they show whether it leans to a side, and hardly whether it leans to them"""
    found = [upright.edges(*picture((x, 1.4, 1), (x, 1.4, -3), lean=(.01, .02))) for x in np.linspace(-.5, .5, 8)]
    lean, unsure = upright.leans(found)
    assert lean[0] == pytest.approx(.01, abs=.001) and unsure[1, 1] > 4 * unsure[0, 0]


def test_too_few_pictures_or_edges_say_nothing():
    e = upright.edges(*picture((0, 1.4, 0), (0, 1.4, -1)))
    assert upright.leans([]) is None and upright.leans([np.tile(e, (30, 1))] * 4) is None and upright.leans([e[:2]] * 9) is None


def test_a_picture_with_nothing_upright_in_it():
    _, down = picture((0, 1.4, 0), (.001, 0, 0))
    _, ahead = picture((0, 1.4, 0), (0, 1.4, -1))
    grey = np.full((H, W, 3), 90.)
    assert len(upright.edges(grey, down)) == len(upright.edges(grey, ahead)) == 0


def test_a_lens_that_cannot_be_makes_no_larger_grid():
    grey, cam = np.zeros((60, 80)), made.rc.Camera([[1e5, 0, 40], [0, 20, 30], [0, 0, 1]], np.eye(4), 80, 60)
    assert upright.drawn(grey, cam) is None


def test_the_pictures_come_from_the_video_and_else_from_the_photos(monkeypatch):
    """300 pictures in the video, of which some are looked at; without ffmpeg the photos have to do"""
    from types import SimpleNamespace as Some
    asked = []

    class Stream:
        def __init__(self, s):
            self.rows = [dict(video=0, world="w" if i % 10 else "other", t=i) for i in range(300)]

        def pictures(self, rows, wide):
            asked.append((len(rows), {r["world"] for r in rows}, wide))
            return [(r, np.zeros((6, 8, 3))) for r in rows]

        def camera(self, r, w, h):
            return w, h
    monkeypatch.setattr(upright.fusion, "Stream", Stream)
    monkeypatch.setattr(upright.fusion, "still_maps", lambda s, world: [Some(picture=lambda: ("a photo", "its camera"))])
    monkeypatch.setattr(upright, "edges", lambda rgb, cam: (rgb if isinstance(rgb, str) else rgb.shape, cam))
    monkeypatch.setattr(upright, "leans", lambda found: found)
    s = Some(names={"frames.jsonl", "video/000.mov"})
    monkeypatch.setattr(upright.shutil, "which", lambda name: name)
    assert upright.scan(s, "w")[0] == ((6, 8, 3), (8, 6)) and asked == [(54, {"w"}, upright.WIDE)]
    monkeypatch.setattr(upright.shutil, "which", lambda name: None)
    assert upright.scan(s, "w") == [("a photo", "its camera")]
