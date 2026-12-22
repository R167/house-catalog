"""slope.py: a floor that falls, and all that only looks like one. Clouds are points 5 cm apart, metres, z up."""
import numpy as np
import pytest

import slope


def floor(high, long=8., wide=3.):
    """A floor with high(x) as its height, and the way that its points look"""
    x, y = (v.ravel() for v in np.meshgrid(np.arange(.025, long, .05), np.arange(.025, wide, .05)))
    z = high(x)
    n = np.c_[-np.gradient(high(np.arange(0, long, .001)), .001)[(x / .001).astype(int)], 0 * x, 0 * x + 1]
    return np.c_[x, y, z], n / np.linalg.norm(n, axis=1)[:, None]


def ramp(at, to, high):
    """level, then a ramp from at to `to` that rises by high, then level"""
    return lambda x: np.interp(x, [at, to], [0, high])


def beyond(p, n):
    return [s for s in slope.slopes(p, n) if s.beyond]


def test_a_floor_that_falls_is_one_floor():
    """14 cm over 8 m, lower at x = 0. Its outer 2 percent do not count, on either side"""
    s, = beyond(*floor(lambda x: .0175 * x))
    assert s.fall == pytest.approx(.134, abs=.004) and s.long == pytest.approx(7.7, abs=.2)
    assert s.ends[0][0] < .5 and s.ends[1][0] > 7.5 and s.middle == pytest.approx(.07, abs=.002) and len(s.z) == 600


def test_a_floor_that_sags_at_one_end():
    """level for 3 m, then 13 cm lower over 5 m, as a deck does"""
    s, = beyond(*floor(ramp(0, 5, .13)))
    z, _ = s.under([[.5, 1.5], [7, 1.5]])
    assert z == pytest.approx([.013, .13], abs=.004)                      # its own height at each place, not that of a straight slope


@pytest.mark.parametrize("high", [
    lambda x: 0 * x,
    ramp(4, 4.15, .05), ramp(4, 4.3, .1),                                    # a step that the depth has rounded off
    ramp(3.4, 4.6, .1), ramp(3, 5, .16),                                     # a ramp between two level floors
    lambda x: .16 * np.floor(x / 2), lambda x: .18 * np.floor(x / .3),       # split levels, and stairs
    lambda x: .08 * x])                                                      # a drive
def test_what_is_no_floor_that_falls(high):
    assert beyond(*floor(high)) == []


def test_a_floor_with_a_hollow_is_not_one_slope():
    """it falls by 14 cm along x, but a hollow of 9 cm along its middle is as much of what it does"""
    p, n = floor(lambda x: .0175 * x, 8., 7.)
    p[:, 2] += .045 * np.cos(2 * np.pi * p[:, 1] / 7)
    s, = slope.slopes(p, n)
    assert s.fall > .13 and s.third < .5 and not s.beyond


def test_a_small_step_parts_two_floors():
    """3 cm between one row of pieces and the next, and 1 cm"""
    at = np.array([[.1, .1], [.3, .1], [.5, .1], [.7, .1]])
    assert slope.together(at, np.array([0, .01, .04, .05])).tolist() == [0, 0, 1, 1]


def test_two_level_floors_with_a_flat_ramp_between_them():
    """1 in 23, so no ramp by its steepness, but all of the fall is in one place"""
    s, = slope.slopes(*floor(ramp(5, 8, .13), 13., 2.))
    assert s.fall > .15 and s.rest < .45 and not s.beyond


@pytest.mark.parametrize("fall, long, seen, more", [(.03, 8., 0, False), (.06, 8., 1, False), (.1, 8., 1, True), (.3, 40., 1, False), (.5, 40., 1, True)])
def test_the_error_of_the_scan(fall, long, seen, more):
    """less than half of it is not worth a word; it grows with the length"""
    found = slope.slopes(*floor(lambda x: fall / long * x, long, 2.))
    assert len(found) == seen and [s.beyond for s in found] == [more] * seen


def test_a_small_floor_says_nothing():
    assert slope.slopes(*floor(lambda x: .045 * x, 2.8)) == [] and slope.slopes(*floor(lambda x: .02 * x, 7., .19)) == []


def test_nothing_level_at_all():
    assert slope.slopes(np.zeros((9, 3)), np.tile([1., 0, 0], (9, 1))) == []


@pytest.fixture
def deck():
    return beyond(*floor(lambda x: .0175 * x))[0]


def test_beside_the_floor_the_slope_goes_on_for_a_metre(deck):
    z, far = deck.under([[8.5, 1.5], [18, 1.5]])
    assert z[0] == pytest.approx(.149, abs=.004) and z[1] < .16 and far == pytest.approx([.6, 10.1], abs=.02)


def test_what_lies_on_the_floor(deck):
    p = np.array([[1, 1, .0175], [7, 1, .1225], [7, 1, .0175], [1, 1, .1225], [7, 1, .2], [12, 1, .16]])
    assert deck.on(p).tolist() == [True, True, False, False, False, False]


def test_the_heights_that_are_written(deck):
    h = np.array(deck.heights())
    assert len(h) == 36 and h[:, 2] == pytest.approx(.0175 * h[:, 0], abs=.001)      # 9 yards by 4


def walk(slides, falls):
    """maps of 2 m each along x, every one of a floor that falls by so much a metre, while the phone's idea of its own height slides by so much a metre"""
    for x0 in np.arange(0, 6.1, .5):
        p, n = floor(lambda x: falls * x, 2.)
        yield p + [x0, 0, (slides + falls) * x0], n


@pytest.mark.parametrize("slides, falls, share", [(0, .0175, 1), (.0175, 0, 0), (.0125, .005, .29)])
def test_each_map_says_whether_the_floor_falls_or_the_phone_slid(deck, slides, falls, share):
    assert slope.shown(walk(slides, falls), deck) == pytest.approx(share, abs=.02)


def test_maps_that_show_too_little_of_it(deck):
    p, n = floor(lambda x: .0175 * x, .4)
    few, ways = np.array([[x, 1, .0175 * x] for x in np.linspace(0, 8, 50)]), np.tile([0, 0, 1.], (50, 1))
    assert slope.shown([(p, n)], deck) is None and slope.shown([(few, ways)], deck) is None and slope.shown([], deck) is None
