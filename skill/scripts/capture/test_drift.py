"""drift.py: a walk that slides away is laid back, and a phone's jump is told from a step in the floor."""
import numpy as np
import pytest

import drift
import made
from place import Place

RNG = np.random.default_rng(4)


def room(n):
    """n points on the floor and three walls of a room of 14 x 16 ft, and the way that each looks"""
    p, n_ = RNG.uniform(0, 1, (n, 3)) * [14, 16, 8], np.zeros((n, 3))
    of = np.arange(n) % 4
    for k, axis, at, way in ((0, 2, 0, 1), (1, 0, 0, 1), (2, 0, 14, -1), (3, 1, 16, -1)):
        p[of == k, axis], n_[of == k, axis] = at, way
    return p, n_


LOST = np.array([[0, 0, 0, 0, 0], [20, 0, 0, 0, 0], [30, .9, -.4, .1, np.radians(2)], [40, 1.3, .3, .1, np.radians(-1)], [60, 1.3, .3, .1, np.radians(-1)]])      # what brings it home, second by second


def lost(t):
    return [np.interp(t, LOST[:, 0], LOST[:, i]) for i in range(1, 5)]


def slid(far=1):
    """What the phone thinks it saw, `far` times as wrong"""
    out = []
    for t in np.arange(0, 60, 1.5):
        p, n = room(120)
        x, y, z, turn = np.multiply(lost(t), [far, far, far, 1])
        eye, c, s = np.array([7 + 2 * np.sin(t / 5), 8 + 3 * np.cos(t / 5), 5]), np.cos(turn), np.sin(turn)
        R = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
        out.append((t, eye, (p - eye - [x, y, z]) @ R + eye, n @ R))
    return out


def test_a_walk_that_slid_is_laid_back():
    """about a second: scipy is loaded, and the whole of `find` runs, as its rounds depend on each other"""
    moves, _, before, after, strong = drift.find(slid(), *room(8000))
    off = abs(moves[:, 1:] - np.array([lost(t) for t in moves[:, 0]])) * [12, 12, 12, 180 / np.pi]
    assert np.nanmean(before) < .65 and np.nanmean(after) > .95
    assert off[:, :3].max() < 1.5 and off[:, 3].max() < .7                  # inches and degrees
    assert (strong[2:-2] > 1).all()


def test_a_walk_that_begins_far_off_is_looked_for_farther_away():
    off = [2.2, 1.8, 0]                                                    # feet: more than the first look reaches
    moves, _, before, after, _ = drift.find([(t, eye, p - off, n) for t, eye, p, n in slid(0)[::2]], *room(8000))
    assert np.nanmean(before) < .3 and np.nanmean(after) > .95 and np.allclose(moves[:, 1:4], off, atol=.2)


@pytest.mark.parametrize("far", [1e6, np.nan, np.inf])
def test_seconds_that_cannot_be_are_refused(far):
    maps = slid()[:3]
    with pytest.raises(SystemExit, match="no drift can be followed"):
        drift.find([maps[0], maps[1], (far, *maps[2][1:])], *room(400))


def floor(y=0.):
    a, b = (v.ravel() for v in np.meshgrid(np.arange(0, 2, .05), np.arange(0, 2, .05)))
    return np.c_[a, y + RNG.normal(0, .004, a.shape), b]


def test_a_phone_whose_height_jumps():
    t, by = drift.jumped([(t, floor(.12 * (t > 30))) for t in range(0, 60, 5)])
    assert t == 35 and by == pytest.approx(.12, abs=.005)


def test_a_phone_that_does_not_jump():
    assert drift.jumped([(t, floor()) for t in range(0, 60, 5)]) is None and drift.jumped([]) is None
    thing = [(t, np.where((floor()[:, :1] < .5) & (t > 30), [0, .12, 0], 0) + floor()) for t in range(0, 60, 5)]      # somebody put a board on a quarter of it
    assert drift.jumped(thing) is None
    more = [(t, floor() + np.where((floor()[:, :1] < 1.2) & (t > 30), [0, .12, 0], 0)) for t in range(0, 60, 5)]      # and on most of it
    assert drift.jumped(more) is None


def test_a_step_is_seen_at_once_and_a_jump_is_not():
    step = [(t, floor() + np.where(floor()[:, :1] < 1, [0, .12, 0], 0)) for t in range(3)]
    jump = [(t, floor(.12 * (t > 0))) for t in range(3)]
    assert drift.both(step, 0, .12) == [0, 1, 2] and drift.both(jump, 0, .12) == []


def test_a_few_points_at_the_other_height_are_no_step():
    p = floor()
    p[:50, 1] += .12
    assert drift.both([(0, p)], 0, .12) == []


def recorded(*heights):
    """a phone 1.4 m up that looks down at the floor, which it has at one height after the other"""
    T = made.look((0, 0, 0), (0, -1.4, -1))
    return made.capture(**made.frames(*[(i / 2, T, [([-9, y - 1, -9], [9, y, 9])]) for i, y in enumerate(heights)]))


def test_the_floor_that_each_map_shows():
    looks = drift.level_looks(recorded(-1.4, -1.3), "w-a")
    assert [t for t, _ in looks] == [0, .5] and [np.median(p[:, 1]) for _, p in looks] == pytest.approx([-1.4, -1.3], abs=.002)
    wall = made.capture(**made.frames((0, made.look((0, 0, 0), (0, -1.4, -1)), [([-9, -9, -9], [9, -1.4, 9]), ([-9, -9, -9], [9, 1, -1.2])])))
    (_, p), = drift.level_looks(wall, "w-a")                                 # of which the lower part is as low as a floor
    assert np.mean(abs(p[:, 1] + 1.4) < .02) > .97
    assert drift.level_looks(made.capture(), "w-a") is None


def test_a_floor_far_off_is_left_out():
    """the phone is 1.4 m over it and looks to a place 4.5 m ahead: what is over 4 m away is no measure"""
    s = made.capture(**made.frames((0, made.look((0, 0, 0), (0, -1.4, -4.5)), [([-9, -9, -9], [9, -1.4, 9])]), grid=(256, 192)))
    (_, p), = drift.level_looks(s, "w-a")
    assert 3.7 < np.linalg.norm(p, axis=1).max() < 4


def test_a_line_for_each_move(capsys):
    """in feet and degrees; the second one was held along x and y only"""
    moves = np.array([[0, .5, -.25, 0, np.radians(2)], [3, 1, 0, .1, 0]])
    drift.say(moves, np.array([0., 1, 3]), np.array([.2, .4, np.nan]), np.array([.8, 1, np.nan]), np.array([[9, 9, 9, 9], [9, 9, .5, .1]]))
    _, first, second = capsys.readouterr().out.splitlines()
    assert first.split() == ["0", "+0.50", "-0.25", "+0.00", "+2.00", "30%", "90%"] and second.split()[:5] == ["3", "+1.00", "+0.00", "+0.10", "+0.00"] and second.endswith("no wall seen   not held: z, turn")


def test_maps_in_the_feet_of_the_house():
    (t, eye, p, n), = drift.looks(recorded(-1.4), "w-a", Place(0, [10, 20, 0]))
    assert np.allclose(eye, [10, 20, 0]) and len(p) == drift.POINTS and np.allclose(p[:, 2], -1.4 / .3048, atol=.01) and np.allclose(n[:, 2], 1, atol=.001)


def test_what_is_said_of_two_floors(monkeypatch, capsys):
    s = made.capture(made.still("0001", t=10.), made.still("0002", t=40.))
    for looks, says in (([(t, floor(.12 * (t > 30))) for t in range(0, 60, 5)], "JUMPED by +0.39 ft at about second 35"), ([(t, floor() + np.where(floor()[:, :1] < 1, [0, .12, 0], 0)) for t in range(3)], "a real step or ramp"),
                        ([(0, floor())], "NOT KNOWN whether")):
        monkeypatch.setattr(drift, "level_looks", lambda *_: looks)
        drift.say_heights(s, "w-a", [0, .12])
        said = capsys.readouterr().out
        assert ("0.39 ft apart" in said) == ("JUMPED" not in said)            # 12 cm; a jump of as much explains it
        assert says in said and ("The first mark after it: 0002" in said) == ("JUMPED" in says)
