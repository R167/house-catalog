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
    assert (np.einsum("mii->mi", strong)[2:-2] > 1).all()


def test_a_walk_that_begins_far_off_is_looked_for_farther_away():
    off = [2.2, 1.8, 0]                                                    # feet: more than the first look reaches
    moves, _, before, after, _ = drift.find([(t, eye, p - off, n) for t, eye, p, n in slid(0)[::2]], *room(8000))
    assert np.nanmean(before) < .3 and np.nanmean(after) > .95 and np.allclose(moves[:, 1:4], off, atol=.2)


def by_a_wall(askew, stray=0):
    """30 s along one wall that runs at 30 degrees over the plan, 60 ft long, with a floor. The phone slides .3 ft away from it. The model has one more surface before the wall, turned by
    `askew` degrees, that the walk truly saw flat; `stray` of the 180 points of each map lie near the end of a pier that they are not of. Gives the maps, the model, and the directions along and across"""
    def flat(n, turn, at, wide):
        a = np.radians(30 + turn)
        w, out = np.array([np.cos(a), np.sin(a), 0]), np.array([np.sin(a), -np.cos(a), 0])
        return RNG.uniform(-wide, wide, (n, 1)) * w + RNG.uniform(1, 7, (n, 1)) * [0, 0, 1] + at, np.tile(out, (n, 1))
    a = np.radians(30)
    along, across = np.array([np.cos(a), np.sin(a), 0]), np.array([np.sin(a), -np.cos(a), 0])
    floor = lambda n: (RNG.uniform(-1, 1, (n, 1)) * along * 30 + RNG.uniform(0, 6, (n, 1)) * across, np.tile([0., 0, 1], (n, 1)))
    end = lambda n, at: (RNG.uniform(0, 3, (n, 1)) * across + RNG.uniform(1, 7, (n, 1)) * [0, 0, 1] + at * along, np.tile(along, (n, 1)))
    model = [flat(6000, 0, 0 * along, 30), flat(2000, askew, .6 * across, 3), floor(4000), end(600, 4)]
    maps = []
    for t in np.arange(0, 30, 1.5):
        eye = 5 * across + [0, 0, 4]
        seen = [flat(80, 0, 0 * along, 6), flat(60, 0, .65 * across, 3), floor(40), end(stray, 3.7)]
        maps.append((t, eye, np.concatenate([p for p, _ in seen]) + .3 * across, np.concatenate([n for _, n in seen])))
    return maps, *(np.concatenate(v) for v in zip(*model)), along, across


@pytest.mark.parametrize("askew, stray", [(8, 0), (0, 4)])
def test_a_long_wall_does_not_hold_a_walk_along_itself(askew, stray):
    """also where something before it is drawn a few degrees askew, or a few points of something else face along it: both seem to say where along it one stands. The walk may go by them, and it is said"""
    maps, V, N, along, across = by_a_wall(askew, stray)
    moves, _, _, _, held = drift.find(maps, V, N)
    assert np.allclose(moves[:, 1:4] @ across, -.3, atol=.07)
    assert all("along 30 degrees" in drift.loose(h) for h in held)


def test_a_post_over_a_wide_floor_holds_a_walk():
    """its two faces are 2 in 100 points of each map, but nearly all that stands upright"""
    def seen(floor, face):
        flat = lambda n, low, high, way: (RNG.uniform(low, high, (n, 3)), np.tile(way, (n, 1)))
        return [np.concatenate(v) for v in zip(flat(floor, (-6, -6, 0), (6, 6, 0), [0., 0, 1]), flat(face, (0, 0, 0), (0, 1, 4), [1., 0, 0]), flat(face, (-1, 0, 0), (0, 0, 4), [0., -1, 0]))]
    slid, eye = np.array([.3, -.2, 0]), np.array([4., -4, 5])
    maps = [(t, eye, p - slid, n) for t in np.arange(0, 30, 1.5) for p, n in [seen(384, 8)]]
    moves, *_, held = drift.find(maps, *seen(6000, 600))
    assert np.allclose(moves[:, 1:4], slid, atol=.05) and not any({"x", "y"} & {*drift.loose(h)} for h in held)


def along_a_wall(segments, seen_as, slid, every=1.5):
    """60 s along what stands between the points of `segments` on the plan, 22 ft of it at a time, with a floor. What is known has `seen_as` in its place. Gives the maps, which are off by `slid`, and what is known"""
    def surface(line, n):
        line = np.array(line, float)
        d = np.diff(line, axis=0)
        k = RNG.choice(len(d), n, p=(size := np.hypot(*d.T)) / size.sum())
        way = np.c_[d[k, 1], -d[k, 0], np.zeros(n)] / size[k, None]
        return np.c_[line[k] + RNG.uniform(0, 1, (n, 1)) * d[k], RNG.uniform(.5, 7, n)], way
    floor = np.c_[RNG.uniform(-34, 34, 9000), RNG.uniform(-12, 2, 9000), np.zeros(9000)], np.tile([0., 0, 1], (9000, 1))
    P, N = (np.concatenate(v) for v in zip(surface(segments, 9000), floor))
    maps = []
    for t in np.arange(0, 60, every):
        eye = np.array([-20 + 40 * t / 60, -6, 5])
        k = RNG.choice(np.flatnonzero(np.linalg.norm(P - eye, axis=1) < 11), 300, False)
        maps.append((t, eye - slid, P[k] - slid, N[k]))
    return maps, *(np.concatenate(v) for v in zip(surface(seen_as, 9000), floor))


def test_an_uneven_wall_does_not_hold_a_walk_along_itself():
    """its pieces are a foot long and up to 17 degrees off"""
    x = np.arange(-32, 33)
    slid = np.array([0, .3, 0])
    moves, _, before, after, held = drift.find(*along_a_wall([[-32, 0], [32, 0]], np.c_[x, np.random.default_rng(1).uniform(-.15, .15, len(x))], slid))
    assert np.allclose(moves[:, 2], .3, atol=.1) and np.nanmean(after) > np.nanmean(before) and all("x" in drift.loose(h) for h in held)


def test_the_last_rounds_run_once(monkeypatch):
    """each round lets a walk creep on along an uneven wall: here .66 ft with them once, and about .9 ft with them twice. The bound lies between, as nothing says where it should stop"""
    monkeypatch.setitem(globals(), "RNG", np.random.default_rng(4))
    x = np.arange(-32, 33, 2)
    moves = drift.find(*along_a_wall([[-32, 0], [32, 0]], np.c_[x, np.random.default_rng(5).uniform(-.25, .25, len(x))], np.array([0, .3, 0]), .5))[0]
    assert abs(moves[:, 1]).max() < .77


def test_a_shallow_corner_holds_a_walk_along_the_wall():
    slid, wall = np.array([.6, .3, 0]), [[-32, 0], [22, 0], [22, -1]]
    moves, _, _, _, held = drift.find(*along_a_wall(wall, wall, slid))
    assert np.allclose(moves[-3:, 1:4], slid, atol=.1) and "x" not in drift.loose(held[-1]) and "x" in drift.loose(held[0])


def test_how_strongly_a_move_is_held():
    """by one map each: 25 readings, good to .12 ft, half on a floor and half on a wall, against what a move changes by: .08 ft up and .25 ft along the plan"""
    wall, floor = np.c_[np.zeros(200), RNG.uniform(-3, 3, (200, 2))], np.c_[RNG.uniform(-3, 3, (200, 2)), np.full(200, -4.)]
    P, N = np.concatenate([wall, floor]), np.repeat([[1., 0, 0], [0, 0, 1]], 200, 0)
    held = drift.find([(t, np.array([3., 0, 0]), P, N) for t in (0., 3, 6)], P, N)[4]
    assert np.allclose([np.diag(h)[:3] for h in held], [12.5 / .0144 * .25 ** 2, 0, 12.5 / .0144 * .08 ** 2], rtol=.01)


def test_ways_that_are_nearly_the_same_are_one():
    turned = lambda *degrees: np.array([[np.cos(a), np.sin(a), 0] for a in np.radians(degrees)])
    ways, of = drift.main_ways(np.concatenate([turned(*[0] * 9, *[90] * 5), turned(8, 188, 180, 30, 97)]))
    assert np.allclose(abs(ways), [[1, 0, 0], [0, 1, 0], [np.cos(np.pi / 6), .5, 0]], atol=.01) and of.tolist() == [0] * 9 + [1] * 5 + [0, 0, 0, 2, 1]


CANCEL = np.array([.0123, -1, 0]) * 1e-3                                  # with its opposite it falls in one cell, and their mean is no direction


@pytest.mark.parametrize("bad", [np.full((1, 3), np.nan), np.array([CANCEL, -CANCEL])])
def test_surfaces_that_look_nowhere(bad):
    """a triangle without a surface has such normals. The search for the main ways ends, and find leaves them out with their points"""
    _, of = drift.main_ways(np.concatenate([[[1., 0, 0]] * 3, bad]))
    assert (of[:3] == of[0]).all() and (of[3:] != of[0]).all()
    maps, V, N, *_ = by_a_wall(0)
    maps, V, N = maps[::4], V[::4], N[::4]                                 # that both are the same is all that counts here
    want = drift.find(maps, V, N)[0]
    assert np.array_equal(drift.find(maps, np.concatenate([V, [[0., 0, 4]] * len(bad)]), np.concatenate([N, bad]))[0], want)
    with pytest.raises(SystemExit, match="has a surface"):
        drift.find(maps, V[:len(bad)], bad)


def test_what_held_a_move():
    wall = lambda degrees: np.outer(w := [np.cos(np.radians(degrees)), np.sin(np.radians(degrees)), 0, 0], w) * 9 + np.diag([0, 0, 9, 9])
    assert [drift.loose(wall(d)) for d in (0, 90, 120)] == [["y"], ["x"], ["along 30 degrees"]]
    assert drift.loose(wall(0) + wall(45)) == [] and drift.loose(np.diag([.5, .5, 9, .1])) == ["x", "y", "turn"]


def test_maps_that_cannot_be_are_refused():
    (t, eye, p, n), *more = slid()[:3]
    for bad in ((eye * np.nan, p, n), (eye, np.full_like(p, np.inf), n), (eye, p, n * np.nan)):
        with pytest.raises(SystemExit, match="are no numbers"):
            drift.find([(t, *bad), *more], *room(400))
    with pytest.raises(SystemExit, match="of one second"):
        drift.find([(t, eye, p, n)] * 3, *room(400))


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
    """in feet and degrees; the second one was held along x only"""
    moves = np.array([[0, .5, -.25, 0, np.radians(2)], [3, 1, 0, .1, 0]])
    drift.say(moves, np.array([0., 1, 3]), np.array([.2, .4, np.nan]), np.array([.8, 1, np.nan]), np.array([np.diag([9, 9, 9, 9]), np.diag([9, .9, .5, .1])]))
    _, first, second, more = capsys.readouterr().out.splitlines()
    assert first.split() == ["0", "+0.50", "-0.25", "+0.00", "+2.00", "30%", "90%"] and second.split()[:5] == ["3", "+1.00", "+0.00", "+0.10", "+0.00"] and second.endswith("no wall seen   not held: y, z, turn") and more.startswith("1 of 2 moves")


def test_a_large_move_names_the_photo_to_look_at(capsys):
    moves = np.array([[0, .1, .1, 0, 0], [3, .2, .2, .2, 0], [6, 0, .4, 0, 0]])
    drift.say(moves, np.array([0., 3, 6]), np.ones(3), np.ones(3), np.array([np.eye(4) * 9] * 3), [("0007", 1.), ("0008", 5.5)])
    _, *rows, more = capsys.readouterr().out.splitlines()
    assert ["LOOK" in r and r[-4:] for r in rows] == [False, "0007", "0008"] and "over 0.3 ft" in more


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
