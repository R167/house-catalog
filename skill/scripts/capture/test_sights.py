"""sights.py: the same spot is known again in a photo from elsewhere, by what is on it. `python -m pytest`, from skill/.

A wall of the capture, z = -2 m, with a picture painted on it: dabs of light and dark. It is seen from two places, and each photo is what a pinhole there sees."""
from types import SimpleNamespace

import numpy as np
import pytest

import fusion
import made
import roomcapture as rc
import sights

FT = .3048
LENS, SMALL = np.array([[600., 0, 399.5], [0, 600., 299.5], [0, 0, 1]]), np.array([[120., 0, 79.5], [0, 120., 59.5], [0, 0, 1]])
AHEAD, ASIDE = made.look([0, 0, 0], [0, 0, -2]), made.look([.9, .2, -.4], [.1, 0, -2])
WALL = [([-3, -3, -2.1], [3, 3, -2])]


def painted(p, seed=1):
    """How light the paint is at points of the wall: 150 dabs, 2 to 6 cm wide, at places made up from the seed"""
    r = np.random.default_rng(seed)
    x, y, wide, light = r.uniform(-1, 1, 150), r.uniform(-.8, .8, 150), r.uniform(.02, .06, 150), r.choice([-90., 90.], 150)
    out = np.full(p.shape[:-1], 128.)
    for a, b, w, v in zip(x, y, wide, light):
        out += v * np.exp(-((p[..., 0] - a) ** 2 + (p[..., 1] - b) ** 2) / (2 * w * w))
    return out.astype("f4")


def photo(T, paint=painted):
    cam = rc.Camera(LENS, T, 800, 600)
    ray = cam.unproject(*np.meshgrid(np.arange(800), np.arange(600)), 1.) - cam.origin
    z = made.seen(SMALL, T, 160, 120, WALL)
    return paint(cam.origin + ray * ((-2 - cam.origin[2]) / ray[..., 2])[..., None]), cam, fusion.Map(0., rc.Camera(SMALL, T, 160, 120), fusion.sure(z, np.full(z.shape, 2)), None)


@pytest.fixture(scope="module")
def ahead():
    return sights.Sights([sights.spots(*photo(AHEAD))])


def test_a_spot_is_known_again_from_elsewhere(ahead):
    """nearer, from the side and from above: what matches is the same spot of the wall, to an inch"""
    other = sights.Sights([sights.spots(*photo(ASIDE))])
    i, j = sights.matches(ahead, other)
    away = np.linalg.norm(ahead.p[i] - other.p[j], axis=1)
    assert len(i) > 40 and np.mean(away < 1 / 12) > .9
    assert np.allclose(ahead.p[:, 1], 2 / FT, atol=.02) and np.allclose(ahead.n, [0, -1, 0], atol=.02)       # 2 m ahead is y = 6.56 ft, and the wall looks back


def test_another_wall_is_not_known(ahead):
    other = sights.Sights([sights.spots(*photo(AHEAD, lambda p: painted(p, 2)))])
    i, j = sights.matches(ahead, other)
    assert np.mean(np.linalg.norm(ahead.p[i] - other.p[j], axis=1) < 1 / 12) < .1 if len(i) else True


def made_up(p, d):
    out = sights.Sights()
    out.p, out.n, out.d, out.size, out.photo = np.array(p, float), np.tile([0., 1, 0], (len(p), 1)), np.array(d, "f4"), np.zeros(len(p), int), np.zeros(len(p), int)
    return out


@pytest.mark.parametrize("x, found", [(30., 9), (9.5, 10)])
def test_what_is_there_twice_is_no_match(x, found):
    """ten spots, 1 ft apart, each like nothing else; an eleventh looks as the last does. 20 ft from it, it could be either; half a foot from it, it is the same thing"""
    d = np.eye(128)[:10]
    a, b = made_up([[k + .5, 0, 0] for k in range(10)] + [[x, 0, 0]], np.r_[d, d[-1:]]), made_up([[k, 0, 0] for k in range(10)], d)
    i, j = sights.matches(a, b)
    assert len(i) == found and (d[i.clip(max=9)] == d[j]).all()


@pytest.mark.parametrize("twin, found", [(30., 9), (9.5, 10)])
def test_what_the_second_walk_has_twice_is_no_match(twin, found):
    """as above, with the eleventh in the other walk: each of the two is like one thing in the first, which is like both"""
    d = np.eye(128)[:10]
    a, b = made_up([[k, 0, 0] for k in range(10)], d), made_up([[k, 0, 0] for k in range(10)] + [[twin, 0, 0]], np.r_[d, d[-1:]])
    assert len(set(sights.matches(a, b)[0])) == found


def test_a_match_is_the_best_both_ways():
    """the eleventh looks somewhat like the tenth, and like nothing else in the first walk. But the tenth of the first has a better one"""
    d, weak = np.eye(128)[:10], np.eye(128)[9:10] * .9
    weak[0, 20] = np.sqrt(1 - .81)
    a, b = made_up([[k, 0, 0] for k in range(10)], d), made_up([[k, 0, 0] for k in range(10)] + [[30, 0, 0]], np.r_[d, weak])
    i, j = sights.matches(a, b)
    assert sorted(j) == list(range(10)) and (i == j).all()


def test_it_says_how_far_it_is(monkeypatch):
    """21 photos and 1 picture of the video"""
    from PIL import Image
    monkeypatch.setattr(sights, "spots", lambda *_: [])
    said, still = [], SimpleNamespace(photo=lambda small: Image.new("L", (8, 6)), cam=rc.Camera(LENS, AHEAD, 8, 6), row=dict(turn_rps=0.))
    s = sights.of([still] * 21, [None] * 21, [(33., None, None, None)], said.append)
    assert said == ["photo 1 of 21", "photo 21 of 21", "the video at second 33"] and s.film == [33.]


def test_what_was_found_is_kept(tmp_path, monkeypatch, ahead):
    monkeypatch.setenv("HOUSE_CAPTURE_CACHE", str(tmp_path / "shared"))
    s, asked = made.capture(), []
    make = lambda: asked.append(1) or ahead
    first, second = (sights.kept(s, "w-a", make) for _ in range(2))
    assert len(asked) == 1 and first is ahead and np.allclose(second.p, ahead.p, atol=1e-5) and (second.d == ahead.d).all() and (second.size == ahead.size).all()
    sights.kept(s, "w-b", make)
    assert len(asked) == 2
