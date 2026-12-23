"""alone.py: a walk that slid is put right by what it saw twice, and what is really crooked, stepped or alike stays so."""
import numpy as np
import pytest

import alone
import drift

STEP = .25


def sheet(at, u, v, long, high, way):
    """Points every STEP along u and v from a corner, and the way that they all look"""
    a, b = np.meshgrid(np.arange(.1, long, STEP), np.arange(.1, high, STEP))
    p = np.array(at, float) + a.reshape(-1, 1) * u + b.reshape(-1, 1) * v
    return p, np.tile(np.array(way, float) / np.linalg.norm(way), (len(p), 1))


def room(x, y, z, askew=0., falls=0.):
    """6 x 7 ft, 3 ft of its walls. askew: how far the west wall runs off over its length. falls: the floor, over its width"""
    X, Y, Z = np.eye(3)
    west, floor = np.array([askew / 7, 1, 0]), np.array([1, 0, falls / 6])
    return [np.concatenate(v) for v in zip(sheet([x, y, z], west, Z, 7, 3, [1, -askew / 7, 0]), sheet([x + 6, y, z], Y, Z, 7, 3, -X), sheet([x, y, z], X, Z, 6, 3, Y),
                                           sheet([x, y + 7, z], X, Z, 6, 3, -Y), sheet([x, y, z], floor, Y, 6, 7, [-falls / 6, 0, 1]))]


# Beside each other with .4 ft of wall between. The second is alike, but .5 ft higher and .6 ft farther along y, its floor falls and the first one's west wall is crooked by .5 ft.
FIRST, SECOND = room(0, 0, 0, askew=.5), room(6.4, .6, .5, falls=.25)


def walk(slid=lambda t: (0, 0, 0, 0), rooms=(FIRST, SECOND), long=90, noise=.02, turns=24):
    """Every 1.5 s a map of the room that one is in, `turns` seconds each time, and through the door a little of the other. slid: what the phone lost by then. Gives the maps, and where their points truly are"""
    rng, maps, true = np.random.default_rng(3), [], []
    for t in np.arange(0, long, 1.5):
        k = int(t // turns) % len(rooms)
        p, n = (np.concatenate(v) for v in zip(*(pick(rng, r, .5 if i == k else .1) for i, r in enumerate(rooms))))
        x, y, z, turn = slid(t)
        eye, c, s = rooms[k][0].mean(0) + [np.sin(t), np.cos(t), 3], np.cos(turn), np.sin(turn)
        R = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
        true.append(p)
        maps.append((t, eye, (p + rng.normal(0, noise, p.shape) - eye - [x, y, z]) @ R + eye, n @ R))
    return maps, true


def pick(rng, r, share):
    k = rng.random(len(r[0])) < share
    return r[0][k], r[1][k]


def put(maps, moves):
    """The points where the moves put them"""
    out = []
    for t, eye, p, _ in maps:
        x, y, z, turn = (np.interp(t, moves[:, 0], moves[:, i]) for i in range(1, 5))
        c, s = np.cos(turn), np.sin(turn)
        out.append((p - eye) @ np.array([[c, s, 0], [-s, c, 0], [0, 0, 1]]) + eye + [x, y, z])
    return out


def worst(got, true):
    """Feet that a map's middle is off, once the whole walk is laid on the truth as one piece"""
    P, Q = np.concatenate(got), np.concatenate(true)
    p, q = P - P.mean(0), Q - Q.mean(0)
    turn = np.arctan2((p[:, 0] * q[:, 1] - p[:, 1] * q[:, 0]).sum(), (p[:, :2] * q[:, :2]).sum())
    c, s = np.cos(turn), np.sin(turn)
    R = np.array([[c, s, 0], [-s, c, 0], [0, 0, 1]])
    return max(np.linalg.norm(((a - P.mean(0)) @ R + Q.mean(0) - b).mean(0)) for a, b in zip(got, true))


def lost(t):
    """up to .9 ft, .2 ft and 2 degrees"""
    return .9 * np.sin(t / 40), .5 * np.sin(t / 25), .2 * np.sin(t / 50), np.radians(2) * np.sin(t / 45)


def test_a_walk_that_slid_is_put_right_and_the_house_keeps_its_shape():
    """The rooms differ by a step, a slope and a wall that is crooked, and all of it stays to within an inch: else a map of the one or the other would be off"""
    maps, true = walk(lost)
    moves, _, _, _, held, before, after, why = alone.find(maps)
    assert why is None and before[0] < .6 and min(after) > .97
    assert worst([m[2] for m in maps], true) > .5 and worst(put(maps, moves), true) < .08
    assert not any(drift.loose(h) for h in held[2:-2])


def test_a_walk_that_did_not_slide_stays():
    maps, _ = walk()
    moves, *_, why = alone.find(maps)
    assert why.startswith("NO DRIFT") and abs(moves[:, 1:4]).max() < .03


def test_two_surfaces_near_each_other_stay_two():
    """A cupboard .5 ft before the wall, seen on the first round only: on the second its doors stand open. The walk does not slide, and is not drawn half a foot toward it"""
    X, Y, Z = np.eye(3)
    shut = [np.concatenate(v) for v in zip(FIRST, sheet([2, .5, 0], X, Z, 3, 3, Y))]
    maps, true = walk(rooms=(shut, FIRST), long=60)
    moves, *_ = alone.find(maps)
    assert worst(put(maps, moves), true) < .05


def test_what_comes_out_double_still_is_not_used():
    """each turn lies 2 ft and 6 degrees from the one before: what lies nearer does not belong together"""
    maps, _ = walk(lambda t: (2 * (t // 24), 1.8 * (t // 24 % 2), 0, .1 * (t // 24)), rooms=(FIRST,))
    *_, why = alone.find(maps)
    assert why.startswith("NOT PUT RIGHT")


def test_a_short_walk_says_nothing():
    maps, _ = walk(long=15)
    *_, before, _, why = alone.find(maps)
    assert "too few walls were seen again" in why and np.isnan(before[0]) and alone.doubled(maps) is None


def test_how_much_lies_double():
    assert alone.doubled(walk()[0]) > .97 and alone.doubled(walk(lambda t: (0, .5 * (t > 45), 0, 0))[0]) < alone.DOUBLE


def test_along_one_wall_nothing_holds():
    """seen again and again, with its floor"""
    X, Y, Z = np.eye(3)
    wall = [np.concatenate(v) for v in zip(sheet([0, 0, 0], X, Z, 20, 5, Y), sheet([0, 0, 0], X, Y, 20, 5, Z))]
    maps, _ = walk(rooms=(wall,), long=72)
    assert all(drift.loose(h) == ["x"] for h in alone.find(maps)[4][1:-1])


def test_numbers_that_are_none():
    maps, _ = walk(long=6)
    maps[1][2][0, 0] = np.nan
    with pytest.raises(SystemExit, match="no number"):
        alone.Walk(maps)


@pytest.mark.parametrize("near, far, taken", [(.8, .83, .7), (.8, .85, 1.5), (.89, .99, 1.5), (.91, .99, .7)])
def test_the_farther_look_has_to_be_clearly_better(monkeypatch, near, far, taken):
    """and is not taken at all where the near one is good enough"""
    monkeypatch.setattr(alone.Walk, "laid", lambda self, x, r, far: np.full(x.shape, far))
    monkeypatch.setattr(alone.Walk, "agrees", lambda self, x: ({0: .5, .7: near, 1.5: far}[x[0, 0]], np.nan, .5, np.zeros(self.n - 1)))
    assert alone.find(walk(long=6)[0])[0][0, 1] == taken


@pytest.mark.parametrize("seen, enough", [(.09, False), (.11, True)])
def test_a_tenth_of_the_walls_has_to_be_seen_again(monkeypatch, seen, enough):
    monkeypatch.setattr(alone.Walk, "agrees", lambda self, x: (.5, np.nan, seen, np.zeros(self.n - 1)))
    maps = walk(long=6)[0]
    assert (alone.doubled(maps) is not None) == enough == ("too few" not in alone.find(maps)[-1])


@pytest.mark.parametrize("many, strength", [(40, 62.5), (80, 93.75)])
def test_how_strongly_a_move_is_held(many, strength):
    """Points of one wall, seen at second 0 and again at 36. Each reading is good to .08 ft, and .1 is asked for: (.1 / .08) squared, 1.5625, for each, and no more than 60 of them count"""
    p = np.c_[np.arange(many) % 20 * .25 + .1, np.zeros(many), np.arange(many) // 20 * .25 + .1]
    seen = np.repeat(p, 2, 0), np.tile([0., 1, 0], (2 * many, 1))
    walk = alone.Walk([(t, np.array([2., 5, 1]), *seen) for t in (0., 36.)])
    held = walk.held(np.zeros((walk.n, 4)))
    assert held[[0, -1], 1, 1] == pytest.approx(strength) and held[1:-1].max() == pytest.approx(0) and held[0, 0, 0] == held[0, 2, 2] == 0


def test_a_photo_is_named_where_a_move_is_not_held(capsys):
    """and not where it is large, as in drift.py: from where a walk is counted says nothing"""
    moves = np.array([[0, .9, 0, 0, 0], [3, .1, 0, 0, 0]])
    drift.say(moves, np.array([1.5]), np.array([.4]), np.array([.9]), np.array([np.eye(4) * 9, np.diag([9, .5, 9, 9])]), [("0007", 1.), ("0008", 3.5)], alone=True)
    _, first, second, *more = capsys.readouterr().out.splitlines()
    assert "LOOK" not in first and second.endswith("not held: y   LOOK AT photo 0008") and "Measure a corner" in more[0] and "Lay the model" not in "".join(more)
