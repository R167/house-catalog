"""slope.py: a floor that falls, and all that only looks like one. Clouds are points 5 cm apart, metres, z up."""
import numpy as np
import pytest

import fusion
import made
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
    assert s.fall > .13 and not s.beyond


def test_a_small_step_parts_two_floors():
    """3 cm between one row of pieces and the next, and 1 cm"""
    at = np.array([[.1, .1], [.3, .1], [.5, .1], [.7, .1]])
    assert slope.together(at, np.array([0, .01, .04, .05])).tolist() == [0, 0, 1, 1]


def test_a_ramp_too_flat_to_be_cut_out_is_one_floor_that_falls():
    """3 in 100 for 4 m between level ends. Each place keeps its own height"""
    s, = beyond(*floor(ramp(3, 7, .12), 10., 2.))
    assert s.under([[1.5, 1], [9, 1]])[0] == pytest.approx([0, .12], abs=.003)


@pytest.mark.parametrize("sign", [1, -1])
def test_only_a_part_of_a_floor_sags_or_rises(sign):
    """level for 6 m, then 13 cm in 3 m: a straight slope through it is no measure of that"""
    s, = slope.slopes(*floor(lambda x: -sign * .13 * np.clip((x - 6) / 3, 0, 1), 9., 4.))
    assert s.partly and not s.beyond and s.part == pytest.approx(.127, abs=.005) and s.down == (sign > 0) and s.there[0] > 8.5


def test_a_floor_that_sags_in_its_middle():
    """both ends are as high, so nothing falls from one to the other"""
    s, = slope.slopes(*floor(lambda x: -.14 * np.clip(1 - abs(x - 4.5) / 3, 0, 1), 9., 4.))
    assert s.fall < slope.WORTH and s.partly and s.down and s.there[0] == pytest.approx(4.5, abs=.3)


def test_a_floor_that_falls_as_a_whole_has_no_part_that_sags():
    s, = beyond(*floor(lambda x: .03 * x, 9., 4.))
    assert s.part > slope.ERROR + slope.LEAN and s.part > s.limit and not s.partly


UP = np.diag([1e-8, 1e-8])


def test_a_level_floor_in_a_scan_that_leans_is_level():
    """what is upright leans by 1.25 in 100 toward -x, as the floor's own upright does"""
    s, = beyond(*floor(lambda x: .0125 * x, 9., 4.))
    true = s.judged((np.array([-.0125, 0]), UP))
    assert not true.beyond and not true.partly and true.fall < .001 and true.lean == pytest.approx(-.0125)
    assert s.fall == pytest.approx(.11, abs=.003)                          # its heights stay those of the scan


def test_a_lean_along_the_floor_is_taken_off_its_fall(deck):
    assert deck.judged((np.array([-.0028, .05]), UP)).lean == pytest.approx(-.0028, abs=1e-4)
    assert deck.judged((np.array([-.0028, 0]), UP)).fall == pytest.approx(.134 * .84, abs=.003)


@pytest.mark.parametrize("lean", [None, (np.array([-.0175, 0]), np.diag([.003 ** 2, 1e-8]))])
def test_where_nothing_upright_holds_the_scan_no_lean_is_taken_off(deck, lean):
    assert deck.judged(lean) is deck and deck.lean is None
    assert deck.judged((np.array([-.0028, 0]), np.diag([1e-8, 1.]))).lean is not None     # across the slope it may be unsure


def test_a_floor_of_too_few_points_is_said():
    p, n = floor(lambda x: 0 * x)
    assert slope.thin(p[::7], n[::7]) and not slope.thin(p, n) and not slope.thin(p[:20], n[:20])


@pytest.mark.parametrize("slides, share", [(False, 1), (True, 0)])
def test_a_map_with_both_in_view_says_whether_a_part_sags(slides, share):
    """maps 4 m long, along a floor that is level for 6 m. Those that see the level part only are not asked"""
    high = lambda x: -.13 * np.clip((x - 6) / 3, 0, 1)
    s, = slope.slopes(*floor(high, 9., 4.))
    maps = []
    for x0 in (0, 1, 4.5, 5):
        p, n = floor(lambda x, x0=x0: 0 * x if slides else high(x + x0), 4.)
        maps.append((p[::8] + [x0, 0, 0], n[::8]))
    s.on = lambda p: np.ones(len(p), bool)
    assert slope.alone(maps, s) == pytest.approx(share, abs=.03) and slope.alone(maps[:2], s) is None


def test_points_and_the_way_they_look_are_turned_with_the_phone(monkeypatch):
    """a camera that looks straight down has the floor ahead of it, 1.5 m off"""
    T = np.array([[1., 0, 0, 2], [0, 0, 1, 1.5], [0, -1, 0, 3], [0, 0, 0, 1]])
    down = made.rc.Camera(np.eye(3), T, 9, 9)
    p, n = np.tile([.5, 0, -1.5], (4, 1)), np.tile([0, 0, 1.], (4, 1))
    monkeypatch.setattr(fusion, "still_maps", lambda s, world: [fusion.Map(1., down, None, None)])
    monkeypatch.setattr(fusion.Map, "points", lambda self: (p, n, None))
    (points, ways), = slope.looks(made.capture(), "w-a", lambda v: v, lambda v: v)
    assert points[0] == pytest.approx([2.5, 0, 3]) and ways[0] == pytest.approx([0, 1, 0])


class Stream:
    """a recording of a map each half second, of a floor that is a metre higher after second 9"""
    rows = [dict(world="w" if t % 5 else "other", t=t / 2, depth=True) for t in range(40)]

    def maps(self, rows):
        self.asked = [r["t"] for r in rows]
        p, n = floor(lambda x: 0 * x, 2.)
        turned = lambda v: v[:, [0, 2, 1]]
        for r in rows:
            m = fusion.Map(r["t"], made.rc.Camera(np.eye(3), np.eye(4), 9, 9), None, None)
            m.points = lambda r=r: (turned(p + [0, 0, r["t"] > 9]), turned(n), None)
            yield m


def test_the_maps_around_a_photo():
    s = Stream()
    at, z = slope.around(s, "w", 5.)
    assert len(s.asked) == slope.FEWMAPS and all(abs(t - 5) < 3 and t % 2.5 for t in s.asked) and s.asked == sorted(s.asked)
    assert at.max(0) == pytest.approx([1.9, 2.9]) and z == pytest.approx(0 * z)
    assert len(slope.around(s, "w", 900.)[1]) == 0


def test_what_walls_found_is_kept_until_the_walk_or_the_code_is_another(tmp_path, monkeypatch):
    """a file, as that is what it is about"""
    name = ["a"]
    monkeypatch.setattr(fusion, "name_of", lambda s, world, *code: "-".join([*name, world]))
    s = made.capture()
    s.path = str(tmp_path / "walk.zip")
    monkeypatch.setenv("HOUSE_CAPTURE_CACHE", str(tmp_path / "shared"))
    assert slope.kept(s, "w") is None
    p, _ = floor(lambda x: .0175 * x)
    slope.keep(s, "w", [p[:, [0, 2, 1]]])
    one, = slope.kept(s, "w")
    assert one.fall == pytest.approx(.134, abs=.004) and one.at[:, 1].max() == pytest.approx(2.975) and slope.kept(s, "other") is None
    slope.keep(s, "w", [])
    assert slope.kept(s, "w") == [] and len(list((tmp_path / "shared").iterdir())) == 1
    s.path = str(tmp_path / "other" / "mine.zip")
    assert slope.kept(s, "w") == []                                         # another agent's copy of the walk
    name[0] = "b"
    assert slope.kept(s, "w") is None


def test_the_name_goes_by_the_code_the_walk_and_its_drift():
    s = made.capture()
    s.contents = lambda: ["a"]
    first = fusion.name_of(s, "w")
    assert first == fusion.name_of(s, "w") and len({first, fusion.name_of(s, "v"), fusion.name_of(s, "w", "slope.py")}) == 3
    s.contents = lambda: ["b"]
    assert fusion.name_of(s, "w") != first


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
