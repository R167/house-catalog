"""together.py: walks are laid beside each other by what they saw of the same rooms, or are left out. `python -m pytest`, from skill/.

Feet, z up, a house of slabs half a foot thick, all 8 ft high:

    y 12 +-----------+----------+
         | hall      | study    |    the hall is x 0..14, y 0..12, the study x 14.5..26, y 0..10, with a door between them at y 3..6
         |           D          |    the hall has a cupboard in one corner and a low chest on one side, the study a cupboard
    y  0 +-----------+----------+
         | cellar, x 0..9, y -20..-12, touches nothing

A walk is a few looks around from where somebody stood. Where the walk began is made up in each test, and join has to find it again."""
from types import SimpleNamespace

import numpy as np
import pytest

import fusion
import made
import place as places
import roomcapture as rc
import sights
import together

FT = .3048
HALL = [([-.5, -.5, 0], [0, 12.5, 8]), ([-.5, -.5, 0], [26.5, 0, 8]), ([-.5, 12, 0], [14.5, 12.5, 8]), ([14, 0, 0], [14.5, 3, 8]), ([14, 6, 0], [14.5, 12.5, 8]), ([14, 3, 7], [14.5, 6, 8])]
STUDY = [([26, -.5, 0], [26.5, 10.5, 8]), ([14, 10, 0], [26.5, 10.5, 8])]
THINGS = [([0, 9, 0], [3, 12, 7]), ([5, 0, 0], [9, 2, 3]), ([23, 0, 0], [26, 2, 6])]
CELLAR = [([-.5, -20.5, 0], [0, -11.5, 8]), ([9, -20.5, 0], [9.5, -11.5, 8]), ([-.5, -20.5, 0], [9.5, -20, 8]), ([-.5, -12, 0], [9.5, -11.5, 8])]
FLAT = [([-1, -21, -.5], [27, 13, 0]), ([-1, -21, 8], [27, 13, 8.5])]
HOUSE = HALL + STUDY + THINGS + CELLAR + FLAT
BARE = [([-.5, -.5, 0], [0, 12.5, 8]), ([14, -.5, 0], [14.5, 12.5, 8]), ([-.5, -.5, 0], [14.5, 0, 8]), ([-.5, 12, 0], [14.5, 12.5, 8]), *FLAT]
LENS = np.array([[50., 0, 47.5], [0, 50., 35.5], [0, 0, 1]])               # 96 x 72 pixels, a wide view
BEGAN = places.Place(np.radians(33), [3, 5, 4.5])                          # where the second walk began


@pytest.fixture(autouse=True, scope="module")
def coarse():
    """one point in .35 ft and not in .2: a third of them, which is most of the time that a fit takes"""
    was, together.FINE = together.FINE, .35
    yield
    together.FINE = was


def walk(name, *eyes, at=places.Place(0, [0, 0, 0]), house=HOUSE, world=None):
    """Looks to seven sides from each eye, a little down, as seen by a phone that began at `at`"""
    level = lambda p: np.array([p[0], p[2], -p[1]]) * FT                   # the house in metres, y up, as the slabs are seen in
    boxes = [tuple(np.sort([level(a), level(b)], axis=0)) for a, b in house]
    maps = []
    for x, y in eyes:
        for turn in np.arange(7) * 2 * np.pi / 7 + .2:
            eye, to = np.array([x, y, 5.]), np.array([x + np.cos(turn), y + np.sin(turn), 4.7])
            z = made.seen(LENS, made.look(level(eye), level(to)), 96, 72, boxes)
            maps.append(fusion.Map(len(maps), rc.Camera(LENS, made.look(at.back(eye), at.back(to)), 96, 72), fusion.sure(z, np.full(z.shape, 2)), None))
    return together.Walk(name, name, world or name, maps, photos=[(f"stills/{i}.jpg", float(i), m) for i, m in enumerate(maps)])


def off(found, true):
    """How far, in feet, the corners of the hall lie from where they are, for a walk that began at `true`"""
    corners = np.array([[0, 0, 0], [14, 0, 8], [0, 12, 8], [14, 12, 0.]])
    return np.linalg.norm(found.points(true.back(corners)) - corners, axis=1).max()


@pytest.fixture(scope="module")
def first():
    return walk("first", (6, 6), (11, 5))


@pytest.fixture(scope="module")
def second():
    return walk("second", (12, 4), (18, 5), at=BEGAN)


def ran(walks, same=(), never=(), **placed):
    units, rest = together.join(walks, placed, same, never, watch=QUIET)
    return {w.name: p for u in units for w, p in u.places()}, {b.name: why for b, why, _ in rest}, units


KNOWN = places.Place(0, [0, 0, 0])
QUIET = together.Watch(say=lambda _: None)


def test_two_walks_that_overlap(first, second):
    at, rest, units = ran([first, second], first=KNOWN)
    assert not rest and off(at["second"], BEGAN) < .1 and off(at["first"], KNOWN) < 1e-9
    assert units[1].fit.share < .01 and units[1].fit.held > together.HELD


def test_what_was_seen_to_be_empty_only_takes_away(first, second):
    """from the places that the plan alone offers: with nothing seen to be empty by one of the two, the best of them can only look better"""
    def top(*blind):
        a, b = together.alone(first), together.alone(second)
        for body, k in ((a, 0), (b, 1)):
            if k in blind:
                body.air = body.air[:0]
        return together.tries(a, b, 1)[0][0]
    assert top() < min(top(0), top(1))


def test_no_picture_of_a_plan_is_kept(first, second, monkeypatch):
    """one of a walk outdoors has hundreds of megabytes. Within one search each is made once, but where there is no room for it"""
    a, b, made_ = together.alone(first), together.alone(second), []
    monkeypatch.setattr(together.Body, "picture", lambda self, *v, draw=together.Body.picture: made_.append(self) or draw(self, *v))
    said = []
    found = together.tries(a, b, 1, said.append)
    assert said == ["lays the plans on each other, 1 of 4"]
    turned = made_.count(b)
    assert set(a.kept) | set(b.kept) <= {"tree", "ways"} and made_.count(a) == 1 < turned
    monkeypatch.setattr(together, "KEEP", 0)
    again = together.tries(a, b, 1)
    assert made_.count(a) == 1 + turned and again[0][0] == found[0][0] and (again[0][2] == found[0][2]).all()


def test_without_a_known_place_the_largest_lies_along_the_axes(first):
    """its walls ran 33 degrees askew where it began"""
    at, rest, _ = ran([first, walk("large", (6, 6), (11, 5), (18, 5), at=BEGAN)])
    assert not rest and np.degrees(at["large"].turn) % 90 == pytest.approx(33, abs=.6)
    assert at["large"].move[:2].tolist() == [0, 0]                         # the others are laid on it
    assert (np.degrees(at["large"].turn - at["first"].turn) - 33 + 180) % 360 - 180 == pytest.approx(0, abs=.5)


def test_a_search_says_how_far_it_is_and_can_be_ended(monkeypatch):
    """nine places are possible, and none is worth a second look"""
    pair, said = corner(monkeypatch), []
    monkeypatch.setattr(together, "tries", lambda a, b, tell: [(1., 0., np.zeros(3))] * 8)
    monkeypatch.setattr(together, "lay", lambda *_, **__: (0., np.zeros(3), 0.))
    monkeypatch.setattr(together, "turns", lambda a, b: [BEGAN.turn])
    assert together.best(*pair, tell=said.append) == [] and said == [f"looks closer at place {i} of 9 that are possible" for i in (1, 9)]


def test_a_walk_that_saw_nothing_of_the_others_is_left_out(first, second):
    at, rest, _ = ran([first, walk("cellar", (4, -16), at=BEGAN)], first=KNOWN)
    assert "cellar" not in at and "cellar" in rest


def test_one_world_goes_together():
    """the cellar has nothing in common with the hall, but it was walked in the same world as the study: where one goes, the other goes. What is given for one holds for both"""
    walks = [bare("first"), bare("cellar", "w"), bare("study", "w")]
    a, b = together.tied(walks, dict(first=KNOWN), [])
    assert (a.fixed, b.fixed) == (True, False) and b.body.name == "cellar + study" and all(off(p, places.Place(0, [0, 0, 0])) < 1e-9 for _, p in b.places())
    b, a = together.tied(walks, dict(study=BEGAN), [])
    assert (a.fixed, b.fixed) == (False, True) and b.body.name == "study + cellar" and all(off(p, BEGAN) < 1e-9 for _, p in b.places())


def test_a_room_that_fits_turned_round():
    a, b = walk("a", (6, 5), (9, 7), house=BARE), walk("b", (5, 7), (10, 5), at=BEGAN, house=BARE)
    at, rest, _ = ran([a, b], a=KNOWN)
    assert "b" not in at and "another place" in rest["b"] and "180 degrees" in rest["b"]


def test_looking_through_a_wall_is_counted(first, second):
    """moved by 3 ft, the second looks through the wall between hall and study"""
    a, b = together.alone(first), together.alone(second)
    right, wrong = (together.Fit(a, b, BEGAN.turn, BEGAN.move + [x, 0, 0]) for x in (0, 3))
    assert right.share < .01 and wrong.share > .1


def test_a_door_that_one_walk_saw_shut_hides_nothing():
    """each walk speaks for itself: b looks through where the door was shut for a, though b2 saw it shut too"""
    shut = [*HOUSE, ([14.1, 3, 0], [14.4, 6, 7])]
    a = together.alone(walk("a", (9, 5), house=shut))
    b = together.alone(walk("b", (9, 5)))
    one = together.Fit(a, b, 0, np.zeros(3))
    b.add(walk("b2", (9, 5), house=shut), KNOWN)
    assert one.through > 100 and together.Fit(a, b, 0, np.zeros(3)).through >= one.through


@pytest.mark.parametrize("fits, why", [
    ([(5000, 50, 40)], None), ([], "next to nothing"), ([(200, 0, 40)], "next to nothing"), ([(5000, 200, 40)], "looks through"), ([(5000, 50, 20)], "hold it"),
    ([(5000, 50, 40), (2600, 0, 40)], "another place"), ([(5000, 50, 40), (2400, 0, 20)], None), ([(5000, 50, 40), (2400, 0, 40)], "another place"), ([(5000, 50, 40), (2600, 400, 40)], None)])
def test_what_is_certain(fits, why):
    """agree, through, held of each place. 5000 and 200: 3.8 % looked through"""
    made_up = []
    for i, (agree, through, held) in enumerate(fits):
        f = object.__new__(together.Fit)
        f.agree, f.through, f.held, f.turn, f.mid = agree, through, held, i * np.pi, np.zeros(3)
        made_up.append(f)
    said = together.verdict(made_up)
    assert said is None if why is None else why in said


@pytest.mark.parametrize("fits, why", [
    ([(5000, 400, 5, 4, 0)], None), ([(5000, 400, 5, 3, 0)], "looks through"), ([(5000, 50, 5, 3, 0)], "hold it"), ([(5000, 700, 5, 4, 0)], "looks through"), ([(5000, 700, 5, 12, 0)], None),
    ([(5000, 1100, 5, 40, 0)], "looks through"), ([(200, 0, 0, 12, 0)], None), ([(5000, 50, 40, 8, 0), (5000, 50, 40, 3, 0)], None), ([(5000, 50, 40, 8, 0), (5000, 50, 40, 4, 0)], "another place"),
    ([(200, 0, 0, 0, 2)], None), ([(5000, 700, 5, 0, 2)], None), ([(5000, 1100, 5, 0, 2)], "looks through"), ([(5000, 50, 5, 0, 1)], "hold it"), ([(5000, 50, 20, 0, 1)], None), ([(5000, 400, 40, 0, 1)], "looks through")])
def test_what_photos_add(fits, why):
    """agree, through, held, spots that look alike in photos, and what the spots that somebody named say. 400, 700 and 1100 of 5000: 7.4, 12.3 and 18 % looked through"""
    made_up = []
    for i, numbers in enumerate(fits):
        f = object.__new__(together.Fit)
        f.agree, f.through, f.held, f.seen, f.named = numbers
        f.spread = True
        f.turn, f.mid = i * np.pi, np.zeros(3)
        made_up.append(f)
    said = together.verdict(made_up)
    assert said is None if why is None else why in said


def fit(agree=10_000, share=0., held=60., seen=0, named=0, spread=True, could=False, at=0.):
    """What was found at a place. share: per cent looked through, of what one walk can say of the other. at: feet along x"""
    f = object.__new__(together.Fit)
    f.agree, f.through, f.held, f.seen, f.named, f.spread, f.could = agree * (1 - share / 100), agree * share / 100, held, seen, named, spread, could
    f.turn, f.mid = 0., np.array([at, 0, 0.])
    return f


@pytest.mark.parametrize("passes, fails, why", [
    (dict(share=2.9), dict(share=3.1), "3% is the most"),
    (dict(share=9.9, seen=4), dict(share=10.1, seen=4), "10% is the most"),
    (dict(share=9.9, seen=4), dict(share=9.9, seen=3), "3% is the most"),
    (dict(share=14.9, seen=12), dict(share=15.1, seen=12), "15% is the most"),
    (dict(share=14.9, seen=12), dict(share=14.9, seen=11), "10% is the most"),
    (dict(share=14.9, named=2), dict(share=15.1, named=2), "15% is the most"),
    (dict(held=36.5), dict(held=35.5), "36 are needed"),
    (dict(held=18.5, named=1), dict(held=17.5, named=1), "18 are needed"),
    (dict(held=10.5, seen=4, spread=False), dict(held=9.5, seen=4, spread=False), "one small patch"),
    (dict(held=0, seen=4), dict(held=0, seen=40, spread=False), "one small patch"),
    (dict(held=0, named=2, spread=False), dict(held=0, named=1, seen=4, spread=False), "one small patch"),
    (dict(agree=301), dict(agree=299), "next to nothing"),
    (dict(agree=200, seen=12), dict(agree=200, seen=11), "next to nothing"),
    (dict(could=True, seen=4), dict(could=True, seen=3), "walls alone")])
def test_each_limit_from_both_sides(passes, fails, why):
    assert together.verdict([fit(**passes)]) is None and why in together.verdict([fit(**fails)])


@pytest.mark.parametrize("other, why", [(dict(seen=4, spread=False), "another place too, 20 ft away"), (dict(seen=3), None)])
def test_a_small_patch_is_enough_to_doubt_another_place(other, why):
    """the second place has little wall and few points, but as many spots as the first: it could not be placed there, yet it may be right"""
    said = together.verdict([fit(held=60, seen=4), fit(agree=1000, held=5, at=20, **other)])
    assert said is None if why is None else why in said


@pytest.mark.parametrize("seen, named, why", [(0, 0, "walls alone"), (3, 0, "walls alone"), (4, 0, None), (0, 1, None)])
def test_walls_alone_are_not_enough_where_photos_could_tell(seen, named, why):
    f = object.__new__(together.Fit)
    f.agree, f.through, f.held, f.seen, f.named, f.could = 5000, 50, 60, seen, named, True
    said = together.verdict([f])
    assert said is None if why is None else why in said


def test_photos_that_show_little_cannot_tell(monkeypatch):
    """six spots in each walk, or as many as are asked for"""
    pair = with_spots(monkeypatch)
    assert not together.Pins(*pair).could
    monkeypatch.setattr(together, "MANY", 6)
    assert together.Pins(*pair).could


SPOTS = np.array([[0, 0, 5], [4, 0, 2], [8, 0, 6], [8, 3, 4], [0, 5, 3], [3, 8, 5.]])      # feet, in the common frame


def known_again(walk_, at, points, film=()):
    """Gives a walk these spots, as it has them, each unlike all others"""
    s = sights.Sights(film=film)
    s.p, s.n = together.rot(np.array(points) - at.move, -at.turn), together.rot(np.tile([0., 1, 0], (len(points), 1)), -at.turn)
    s.d, s.size, s.photo = np.eye(128, dtype="f4")[:len(points)], np.zeros(len(points), int), np.zeros(len(points), int)
    walk_.look = s
    return walk_


def with_spots(monkeypatch, points=SPOTS):
    """Two walks of which only the spots are there; the second began at BEGAN"""
    monkeypatch.setattr(sights, "matches", lambda a, b: (np.arange(len(a.p)), np.arange(len(b.p))))
    return together.alone(known_again(bare("a"), KNOWN, points)), together.alone(known_again(bare("b"), BEGAN, points))


CORNER = np.array([[x, 0, z] for x in range(9) for z in range(1, 8)] + [[0, y, z] for y in range(1, 9) for z in range(1, 8)], float)      # two walls that meet, a point in each foot: 63 and 56
WAYS = np.repeat([[0., 1, 0], [1, 0, 0]], [63, 56], axis=0)


def corner(monkeypatch, points=SPOTS):
    """Two walks that saw the two walls and these spots, the first in two photos; the second began at BEGAN"""
    a, b = with_spots(monkeypatch, points)
    a.walks[0].look.photo[::2] = 1
    for body, at in ((a, KNOWN), (b, BEGAN)):
        w = body.walks[0]
        w.p, w.n = together.rot(CORNER - at.move, -at.turn), together.rot(WAYS, -at.turn)
    return together.alone(a.walks[0]), together.alone(b.walks[0])


def test_what_the_photos_show_counts_in_a_fit(monkeypatch):
    a, b = corner(monkeypatch)
    monkeypatch.setattr(together, "MANY", 6)
    with_, without = (together.Fit(a, b, BEGAN.turn, BEGAN.move, pins=p) for p in (together.Pins(a, b), None))
    assert (with_.seen, with_.spread, with_.could) == (6, True, True) and (without.seen, without.spread, without.could) == (0, False, False)
    assert with_.good == pytest.approx(without.good + 6 / 12)
    assert not together.Fit(a, b, BEGAN.turn, BEGAN.move + [1, 0, 0], pins=together.Pins(a, b)).seen
    a.walks[0].look.photo[:] = 0
    assert not together.Fit(a, b, BEGAN.turn, BEGAN.move, pins=together.Pins(a, b)).spread


@pytest.mark.parametrize("blind, through", [("b", 119), ("a", 63)])
def test_each_walk_is_asked_about_the_other(monkeypatch, blind, through):
    """a saw the wall along x alone, 63 points, and b both walls, 119. One of them looks through all that it is asked about, the other says nothing"""
    a, b = corner(monkeypatch)
    a.p, a.n = a.p[:63], a.n[:63]
    monkeypatch.setattr(together, "looked", lambda walks, p: [(np.zeros(len(p), bool), np.full(len(p), w.name != blind)) for w, _ in walks])
    assert together.Fit(a, b, BEGAN.turn, BEGAN.move).through == through


def test_the_wall_that_holds_is_that_of_the_direction_with_less(monkeypatch):
    """63 points look along y and 56 along x, each for a cube of .35 ft"""
    a, b = corner(monkeypatch)
    assert together.Fit(a, b, BEGAN.turn, BEGAN.move).held == pytest.approx(56 * .35 ** 2)


@pytest.mark.parametrize("aside, turned, same", [(.45, 0, True), (.55, 0, False), (0, 30, True), (0, 45, False)])
def test_how_near_two_spots_are_one(monkeypatch, aside, turned, same):
    """half a foot, and a surface that looks the same way to 37 degrees"""
    pins = together.Pins(*with_spots(monkeypatch))
    pins.m = together.rot(pins.m, np.radians(turned))
    assert (pins.on(BEGAN.turn, BEGAN.move + [aside, 0, 0]) == same).all()


def test_spots_in_one_foot_are_one(monkeypatch):
    """six in the first walk, of which the second has three in one place"""
    pins = together.Pins(*with_spots(monkeypatch))
    pins.p, pins.q = SPOTS + .5, np.r_[SPOTS[:4], SPOTS[3:4] + .1, SPOTS[3:4] + .2]
    assert pins.separate(np.arange(6)) == 4 and pins.separate(np.arange(3)) == 3


@pytest.mark.parametrize("points, photos, spread", [
    ([[0, 0, 7], [.7, 0, 7.1], [1.4, 0, 7], [2.1, 0, 7]], [0, 0, 0, 0], False),                                      # on the head of a window
    ([[0, 0, 7], [.7, 0, 7.1], [1.4, 0, 7], [2.1, 0, 7]], [0, 0, 1, 1], False),
    ([[0, 0, 7], [3, 0, 7], [6, 0, 7], [9, 0, 7]], [0, 0, 0, 0], False),                                             # far apart, but all from one photo
    ([[0, 0, 0], [0, 0, 3], [0, 0, 5], [0, 0, 7]], [0, 0, 1, 1], False),                                             # above each other
    ([[0, 0, 7], [2, 0, 7], [5.9, 0, 7]], [0, 0, 1], False), ([[0, 0, 7], [2, 0, 7], [6.1, 0, 7]], [0, 0, 1], True)])
def test_a_small_patch_is_not_spread(monkeypatch, points, photos, spread):
    a, b = with_spots(monkeypatch, points)
    a.walks[0].look.photo = np.array(photos)
    pins = together.Pins(a, b)
    assert pins.spread(np.arange(len(points))) == spread and not pins.spread(np.zeros(len(points), bool))


def test_spots_that_look_alike_give_the_place(monkeypatch):
    pins = together.Pins(*with_spots(monkeypatch))
    (turn, move), *others = pins.tries([BEGAN.turn + q * np.pi / 2 for q in range(4)])
    assert not others and turn == BEGAN.turn and np.allclose(move, BEGAN.move) and pins.on(turn, move).all() and pins.separate(pins.on(turn, move)) == 6
    assert not together.Pins(*with_spots(monkeypatch, SPOTS[:3])).tries([BEGAN.turn])                          # three can be chance


def metres(at, p):
    return at.back(np.array(p, float)[None])[0]


@pytest.mark.parametrize("points, turns", [(SPOTS[:2], [33]), (SPOTS[[1, 1]], [10, 100])])
def test_spots_that_somebody_named_give_the_place(points, turns):
    """two that are 4 ft apart say how it is turned; one place twice leaves the turns that the walls allow. Named from the one or from the other walk"""
    told = [("a", "b", metres(KNOWN, points[0]), metres(BEGAN, points[0])), ("b", "a", metres(BEGAN, points[1]), metres(KNOWN, points[1]))]
    pins = together.Pins(together.alone(bare("a")), together.alone(bare("b")), told)
    found = pins.tries(np.radians([10, 100]))
    assert np.allclose(np.degrees([t for t, _ in found]), turns) and all(pins.off(*f) < 1e-6 for f in found) and pins.sure() == (len(turns) == 1)
    assert pins.off(found[0][0], found[0][1] + [0, 3, 4]) == pytest.approx(5)


def test_named_spots_that_are_not_one_thing(first, second):
    """4 ft apart in the first walk, 9 in the second"""
    told = [("first", "second", metres(KNOWN, p), metres(BEGAN, q)) for p, q in (([0, 0, 5], [0, 0, 5]), ([4, 0, 5], [9, 0, 5]))]
    with pytest.raises(together.Clash, match="4.0 ft from each other in first and 9.0 ft in second"):
        together.join([first, second], told=told, watch=QUIET)


def test_a_named_spot_places_a_walk_that_walls_leave_open(first):
    """Of the second walk only the wall along x and the floor are there: it could lie anywhere along them. Two spots say where"""
    part = walk("part", (12, 4), at=BEGAN)
    own = BEGAN.points(together.rot_back(part.p))
    k = own[:, 1] < .1
    part.p, part.n = part.p[k], part.n[k]
    told = [("first", "part", metres(KNOWN, p), metres(BEGAN, p)) for p in ([5, 2, 3], [9, 2, 3])]
    assert "part" in ran([first, part], first=KNOWN)[1]
    units, rest = together.join([first, part], dict(first=KNOWN), told=told, watch=QUIET)
    assert not rest and off(units[1].places()[0][1], BEGAN) < .1


def test_the_photos_that_share_most_are_asked_about(monkeypatch):
    a, b = with_spots(monkeypatch)
    for w, photos in ((a.walks[0], [0, 1, 1, 1, 1, 1]), (b.walks[0], [2, 2, 2, 2, 2, 0])):
        w.look.photo, w.photos, w.look.film = np.array(photos), [("stills/0.jpg", 0., None), ("stills/1.jpg", 1., None)], [44.]
    fit = object.__new__(together.Fit)
    fit.turn, fit.move, fit.at = BEGAN.turn, BEGAN.move, [BEGAN]
    one, two, at, ((f, t, p), (g, u, q)) = together.question(a, b, fit, together.Pins(a, b))
    assert (one, two, f, t, g, u) == ("a", "b", "stills/1.jpg", 1., None, 44.) and np.allclose(KNOWN.points(p), BEGAN.points(q)) and np.isclose(KNOWN.points(p), SPOTS[1:5]).all(1).any()


def test_what_a_placed_walk_says(first, second):
    cellar = together.alone(walk("cellar", (4, -16)))
    a = together.alone(first)
    assert together.said(together.Fit(a, cellar, 0, np.zeros(3)))[0] == "not seen by the placed walk"
    right, wrong = (together.said(together.Fit(a, together.alone(second), BEGAN.turn, BEGAN.move + [x, 0, 0]))[1] for x in (0, 3))
    assert right is None and "looks through" in wrong


# ---- two rooms of one shape, 20 ft apart, each with a bed and a wardrobe, and a corridor along both. Nothing in the walls tells a walk in one from a walk in the other

def bedroom(x):
    return [([x - .5, -.5, 0], [x, 11.5, 8]), ([x + 12, -.5, 0], [x + 12.5, 11.5, 8]), ([x - .5, -.5, 0], [x + 12.5, 0, 8]), ([x - .5, 11, 0], [x + 8, 11.5, 8]), ([x + 11, 11, 0], [x + 12.5, 11.5, 8]), ([x + 8, 11, 7], [x + 11, 11.5, 8]),
            ([x, 3, 0], [x + 6.5, 8, 2]), ([x + 9, 0, 0], [x + 12, 2, 7])]


ALIKE = [*bedroom(0), *bedroom(20), ([-.5, 15, 0], [32.5, 15.5, 8]), ([-.5, 11.5, 0], [0, 15.5, 8]), ([32, 11.5, 0], [32.5, 15.5, 8]), ([12.5, 11, 0], [19.5, 11.5, 8]), ([-2, -2, -.5], [34, 18, 0]), ([-2, -2, 8], [34, 18, 8.5])]
LAST = places.Place(1., [2, 2, 4])                                         # where the walk through both began
WRONG = "a", "b", places.Place(BEGAN.turn, BEGAN.move - [20, 0, 0])        # b in the room of a


@pytest.fixture(scope="module")
def alike():
    a, b = walk("a", (8, 5), (9, 8), house=ALIKE), walk("b", (28, 6), (29, 8), at=BEGAN, house=ALIKE)
    return a, b, walk("c", (9, 8), (9.5, 12), (20, 13.2), (29.5, 12), (29, 8), at=LAST, house=ALIKE)


def test_a_room_like_another_is_asked_about_not_claimed(alike):
    a, b, _ = alike
    _, _, units = ran([a, b], a=KNOWN)
    one, two, at, photos = units[1].ask
    assert not units[1].fixed and (one, two) == ("a", "b") and off(at, WRONG[2]) < .1
    assert photos[0][0].endswith(".jpg") and photos[1][0].endswith(".jpg") and photos[0][2].shape == (3,)


def test_what_the_photos_ruled_out_is_not_said_again(alike):
    a, b, _ = alike
    at, rest, _ = ran([a, b], never=[("b", "a", together.off(WRONG[2], KNOWN))], a=KNOWN)      # said the other way round, too
    assert "b" not in at and "b" in rest


def test_a_walk_through_both_takes_the_place_back(alike):
    """b alone fits the room of a. c went through two such rooms, so b is not put into either, and c is asked about both"""
    units, rest = together.join(alike, dict(a=KNOWN), watch=QUIET)
    assert [u.body.name for u in units] == ["a"]
    asked = {b.name: [at for *_, at, _ in asks] for b, _, asks in rest}
    assert len(asked["c"]) == 2 and min(off(at, LAST) for at in asked["c"]) < .1 and "c went through more than one" in dict((b.name, why) for b, why, _ in rest)["b"]


def test_what_was_confirmed_leads_to_the_right_room(alike):
    at, rest, units = ran(alike, same=[("a", "c", LAST)], never=[WRONG], a=KNOWN)
    assert not rest and off(at["c"], LAST) < 1e-9 and off(at["b"], BEGAN) < .1
    assert [u.fixed for u in units] == [True, False] and units[0].body.name == "a + c"


def test_what_was_confirmed_holds_said_either_way_round():
    for same in (("a", "c", LAST), ("c", "a", together.off(LAST, KNOWN))):
        u, = together.tied([bare("a"), bare("c")], dict(a=BEGAN), [same])
        assert u.fixed and off(u.places()[1][1], together.on(BEGAN, LAST)) < 1e-9


# ---- the photos to compare

def test_the_two_photos_show_one_spot_on_a_thing(first, second):
    a, b = together.alone(first), together.alone(second)
    one, two, at, photos = together.question(a, b, together.Fit(a, b, BEGAN.turn, BEGAN.move))
    assert (one, two) == ("first", "second") and off(at, BEGAN) < 1e-9
    seen, spots = [], []
    for (file, t, point), walk_, p in zip(photos, (first, second), (KNOWN, BEGAN)):
        assert file == f"stills/{int(t)}.jpg" and fusion.seen_through(np.array([point]), [walk_.photos[int(t)][2]])[0][0] > 0
        seen.append(fusion.seen_through(p.back(BEGAN.points(together.rot_back(second.p))), [walk_.photos[int(t)][2]])[0] > 0)
        spots.append(p.points(np.array([point]))[0])
    assert (seen[0] & seen[1]).sum() >= together.SHARED and np.allclose(*spots)
    assert any((spots[0] > np.array(low) - 1).all() and (spots[0] < np.array(high) + 1).all() for low, high in THINGS)


def test_no_photo_can_confirm_what_no_two_show(first):
    cellar = walk("cellar", (4, -16))
    a, b = together.alone(first), together.alone(cellar)
    assert together.question(a, b, together.Fit(a, b, 0, np.zeros(3)))[3] is None


def test_a_sliver_that_two_photos_share_is_not_enough(first, second, monkeypatch):
    monkeypatch.setattr(together, "SHARED", 10_000)
    a, b = together.alone(first), together.alone(second)
    assert together.question(a, b, together.Fit(a, b, BEGAN.turn, BEGAN.move))[3] is None


@pytest.mark.parametrize("things, photos", [([], False), ([([0, 8, 0], [5, 12, 2.5])], True)])
def test_an_empty_corner_confirms_nothing(things, photos):
    """both look at the walls, corners and floor of a room. Only with a chest in it is there something to compare"""
    a, b = (together.alone(walk(n, eye, house=BARE + things)) for n, eye in (("a", (6, 6)), ("b", (7, 5))))
    assert bool(together.question(a, b, together.Fit(a, b, 0, np.zeros(3)))[3]) == photos


def test_the_edge_of_a_thing_is_what_stands_out():
    """a floor, and a table 3 ft over it whose top goes from x = 0 to 5, with one side at 5. The top alone is flat"""
    x, y = (v.ravel() for v in np.meshgrid(np.arange(.1, 5, .2), np.arange(.1, 3, .2)))
    p = np.r_[np.c_[x, y, 0 * x], np.c_[x, y, 0 * x + 3.1], np.c_[0 * x + 4.9, y, x / 5 + 2.1]]
    n = np.repeat([[0, 0, 1.], [0, 0, 1], [1, 0, 0]], len(x), axis=0)
    thing, _ = together.standing(SimpleNamespace(p=p, n=n, floors=[0.]))
    assert thing.any() and p[thing, 0].min() > 4 and p[thing, 2].min() > 2.9


def test_the_ring_is_on_what_both_photos_show(monkeypatch):
    """the first photo of a shows the large thing at x = 0 and a little of the one at 9, the second photo of b only the one at 9"""
    x = np.repeat([0., 9], [90, 30]) + np.tile(np.arange(30) / 100, 4)
    w = SimpleNamespace(p=np.c_[x, x * 0, x * 0], n=None)
    photos = lambda *shown: [(f"{i}.jpg", i, lambda q, s=s: s(q[:, 0] / .3048)) for i, s in enumerate(shown)]
    a, b = (SimpleNamespace(name=n, p=w.p, photos=v) for n, v in (("a", photos(lambda x: x > -1)), ("b", photos(lambda x: x < -1, lambda x: x > 8))))
    monkeypatch.setattr(fusion, "seen_through", lambda q, maps: (maps[0](q).astype(int), None))
    monkeypatch.setattr(together, "standing", lambda w: (np.ones(120, bool), (w.p[:, 0] > 5).astype(int)))
    *_, ((one, _, p), (two, _, q)) = together.question(SimpleNamespace(walks=[a], at=[KNOWN]), SimpleNamespace(walks=[b]), SimpleNamespace(by={}, at=[KNOWN]))
    assert (one, two) == ("0.jpg", "1.jpg") and np.allclose(p, q) and 9 <= p[0] / .3048 < 9.3


# ---- answers that cannot all be right

def moved(x, turn=0.):
    return places.Place(np.radians(turn), [x, 0, 0])


@pytest.mark.parametrize("same, never, why", [
    ([("a", "b", moved(5)), ("a", "b", moved(8))], [], "--same a b 0.00 8.00 0.00 0.00 contradicts --same a b 0.00 5.00 0.00 0.00: b would lie in two places, 3.0 ft apart"),
    ([("a", "b", moved(5)), ("a", "b", moved(5, 9))], [], "turned by 9 degrees"),
    ([("a", "b", moved(5)), ("b", "c", moved(5)), ("a", "c", moved(14))], [], "--same b c 0.00 5.00 0.00 0.00 contradicts --same a b 0.00 5.00 0.00 0.00 and --same a c 0.00 14.00"),
    ([("a", "b", moved(5))], [("b", "a", moved(-5))], "--not b a 0.00 -5.00 0.00 0.00 contradicts --same a b 0.00 5.00"),
    ([("a", "placed", moved(5))], [], "--same a placed 0.00 5.00 0.00 0.00 contradicts the places that were given"),
    ([("a", "b", moved(5)), ("b", "c", moved(5)), ("a", "c", moved(10.5))], [("a", "b", moved(9))], None)])
def test_answers_that_contradict_each_other(same, never, why):
    walks, placed = [bare(n) for n in ("a", "b", "c", "placed")], dict(a=KNOWN, placed=moved(30))
    if why is None:
        assert together.tied(walks, placed, same, never)[0].body.name == "a + b + c"
    else:
        with pytest.raises(together.Clash) as e:
            together.tied(walks, placed, same, never)
        assert why in str(e.value) and len(str(e.value).splitlines()) == 1
    if why and "given" not in why:                                         # also where none of them has a given place
        with pytest.raises(together.Clash):
            together.tied(walks, {}, same, never)


def test_an_answer_that_looks_through_walls(first, second):
    """also where another walk is between the two"""
    three = places.Place(BEGAN.turn, BEGAN.move + [3, 0, 0])
    for walks, same in (([first, second], [("first", "second", three)]), ([first, bare("m"), second], [("first", "m", moved(0)), ("m", "second", three)])):
        with pytest.raises(together.Clash, match="look through each other's walls") as e:
            together.tied(walks, dict(first=KNOWN), same)
        assert all(together.answer(*s) in str(e.value) for s in same)
    assert together.tied([first, second], dict(first=KNOWN), [("first", "second", BEGAN)])[0].fixed
    with pytest.raises(together.Clash, match="first and second then look through"):      # tied to another walk with a given place, not to the one it looks through
        together.tied([first, bare("m"), second], dict(first=KNOWN, m=KNOWN), [("m", "second", three)])


def test_a_place_that_is_given_stays():
    """two walks of one world, each with its own place"""
    u, = together.tied([bare("a", "w"), bare("b", "w"), bare("c")], dict(a=KNOWN, b=moved(.4)), [("b", "c", moved(1))])
    assert [p.move[0] for _, p in u.places()] == [0, .4, 1.4]


SLIGHT = np.radians(5)


@pytest.mark.parametrize("place, out", [(moved(0), True), (moved(1), True), (moved(2), False), (moved(0, 12), False), (moved(0, 5), False),
                                       (places.Place(SLIGHT, np.array([40, 30, 7]) - together.rot(np.array([[40., 30, 7]]), SLIGHT)[0]), True)])
def test_what_is_ruled_out_is_a_place_and_a_little_around_it(place, out):
    """the walk lies 50 ft from where it began, at 40, 30, 7, and it is there that it counts how far it is moved: 5 degrees are 4.4 ft"""
    a, b = bare("a"), bare("b")
    b.p = np.array([[40., 30, 7]])
    fit = object.__new__(together.Fit)
    fit.at = [place]
    assert together.ruled_out(SimpleNamespace(walks=[a], at=[KNOWN]), SimpleNamespace(walks=[b]), fit, [("a", "b", KNOWN)]) == out


# ---- the parts

def test_places_in_places():
    """turned a quarter to the left, one ahead along x is one along y"""
    quarter = places.Place(np.pi / 2, [5, 0, 0])
    p = together.on(quarter, places.Place(0, [1, 0, 2]))
    assert np.allclose(p.move, [5, 1, 2]) and np.isclose(p.turn, np.pi / 2)
    slid = together.on(quarter, places.Place(0, [0, 0, 0], drift=np.array([[7., 1, 0, 2, .1]]))).drift
    assert np.allclose(slid, [[7, 0, 1, 2, .1]])                           # the drift is in feet of the frame that it is told in
    assert np.allclose(together.off(quarter, p).move, [1, 0, 2]) and np.isclose(together.off(quarter, p).turn, 0)


def test_a_body_moves_with_all_that_it_saw(first):
    b = together.Body()
    b.add(first, places.Place(np.pi / 2, [5, 0, 0]))
    for has, was in ((b.p, first.p), (b.air, first.air)):
        assert np.allclose(has, np.c_[5 - was[:, 1], was[:, 0], was[:, 2]])
    (_, p), = together.Unit(together.alone(first, places.Place(0, [1, 0, 0])), np.pi / 2, [5, 0, 0]).places()
    assert np.allclose(p.move, [5, 1, 0])


def test_a_walk_of_a_capture():
    """a floor 1.524 m under where the phone began is 5 ft under it. The photo is kept by its file and second"""
    boxes = [([-3, -2, -3], [3, -1.524, 3]), ([-3, -2, -3.5], [3, 2, -3])]
    s = made.capture(made.still("0007", made.look([0, 0, 0], [0, -.5, -3]), boxes, t=4.), planes_json=[made.level("f", -1.524, -3, -3, 3, 3)])
    w = together.walk(s, "made-up")
    assert w.floors == pytest.approx([-5]) and [(f, t) for f, t, _ in w.photos] == [("stills/0007.jpg", 4.)]


def test_a_walk_that_lies_a_little_off_is_settled(first, second):
    a, b = together.Unit(together.alone(first), fixed=True), together.Unit(together.alone(second), BEGAN.turn, BEGAN.move + [.2, -.1, .1])
    together.settle([a, b])
    assert off(b.places()[0][1], BEGAN) < .02


GOOD, BAD = (5000, 0, 90), (5000, 2000, 90)


def scripted(monkeypatch, finds, fits):
    """join, with what is found on the walks that are placed, and how it fits there, by their names. Nothing is computed"""
    Fit = together.Fit

    def fit(numbers):
        f = object.__new__(Fit)
        f.agree, f.through, f.held = numbers
        f.turn, f.move, f.mid, f.by, f.good, f.at = 0., np.zeros(3), np.zeros(3), {"a": 1}, 1., [KNOWN]
        return f
    monkeypatch.setattr(together, "best", lambda a, b, *_, **__: [fit(finds(a.name, b.name))])
    monkeypatch.setattr(together, "Fit", lambda a, b, *_, **__: fit(fits(a.name, b.name)))
    monkeypatch.setattr(together, "firm", lambda *_: (0., np.zeros(3)))
    monkeypatch.setattr(together, "question", lambda *_, **__: None)
    settled = []
    monkeypatch.setattr(together, "settle", lambda units, **_: settled.append([u.body.name for u in units]))
    return settled


def bare(name, world=None):
    return together.Walk(name, name, world or name, [])


def test_what_comes_later_speaks_against_what_was_placed(monkeypatch):
    """b fits a, and so does c. c came in the same round, and beside both b looks through its walls"""
    settled = scripted(monkeypatch, lambda a, b: BAD if b == "b" and "c" in a else GOOD, lambda a, b: GOOD)
    at, rest, _ = ran([bare("a"), bare("b"), bare("c")], a=KNOWN)
    assert sorted(at) == ["a", "c"] and "looks through" in rest["b"] and settled == [["a", "b", "c"]]


def test_what_was_placed_in_the_same_round_has_a_say(monkeypatch):
    scripted(monkeypatch, lambda a, b: GOOD if a == "a" else BAD, lambda a, b: BAD if b == "c" and "b" in a else GOOD)
    at, rest, _ = ran([bare("a"), bare("b"), bare("c")], a=KNOWN)
    assert sorted(at) == ["a", "b"] and "looks through" in rest["c"]


def test_what_would_help_after_one_named_spot():
    f = object.__new__(together.Fit)
    f.named, f.by = 1, {}
    assert "one more spot" in together.helps(None, [f])
    f.named = 2
    assert "look at them again" in together.helps(None, [f])


@pytest.mark.parametrize("by, agree, where", [({"a": 5, "b": 900}, 5000, "a placed walk, perhaps of b, both show"), ({"a": 5}, 100, "a placed walk both show")])
def test_what_would_help(by, agree, where):
    f = object.__new__(together.Fit)
    f.agree, f.through, f.by = agree, 0, by
    assert where in together.helps(None, [f]) and "a placed walk both show" in together.helps(None, [])


def test_what_fits_only_together_is_tried_again_together(monkeypatch):
    """b and c fit neither on a, but on each other, and both of them on a. d fits nowhere"""
    good = {("b", "c"), ("a", "b + c"), ("a + c", "b"), ("a + b", "c")}
    scripted(monkeypatch, lambda a, b: GOOD if (a, b) in good else BAD, lambda a, b: GOOD)
    walks = [bare(n) for n in "abcd"]
    at, rest, _ = ran(walks, a=KNOWN)
    assert sorted(at) == ["a", "b", "c"] and list(rest) == ["d"]
    good.remove(("a", "b + c"))
    at, rest, _ = ran(walks, a=KNOWN)
    assert sorted(at) == ["a"] and sorted(rest) == ["b + c", "d"]


def test_nothing_is_looked_for_twice(monkeypatch):
    """a, then b fits, c does not. Each is looked for once on each set of placed walks: b and c on a, c on a and b, and whether c saw two places for b"""
    asked = []
    scripted(monkeypatch, lambda a, b: asked.append((a, b)) or (BAD if b == "c" or a == "c" else GOOD), lambda a, b: GOOD)
    ran([bare("a"), bare("b"), bare("c")], a=KNOWN)
    assert sorted(asked) == [("a", "b"), ("a", "c"), ("a + b", "c"), ("c", "b")]


@pytest.mark.parametrize("never, at", [([], ["a"]), ([("c", "b", moved(50))], ["a", "b"])])
def test_a_second_place_that_was_ruled_out_does_not_count(monkeypatch, never, at):
    """c, which is left out, has two places for b, 50 ft apart"""
    scripted(monkeypatch, lambda a, b: BAD if b == "c" else GOOD, lambda a, b: GOOD)
    one = together.best

    def best(a, b, *_, **__):
        here, there = one(a, b) + one(a, b)
        there.at = [moved(50)]
        there.mid = np.array([50., 0, 0])
        return [here, there] if a.name == "c" else [here]
    monkeypatch.setattr(together, "best", best)
    assert sorted(ran([bare("a"), bare("b"), bare("c")], never=never, a=KNOWN)[0]) == at


# ---- the time

def test_a_watch_says_when_and_ends_what_takes_too_long():
    now, said = [100.], []
    watch = together.Watch(2, said.append, lambda: now[0])
    now[0] = 219
    watch("reads a")
    assert said == ["  119 s  reads a"] and not watch.over()
    now[0] = 220
    with pytest.raises(together.Late, match="reads b"):
        watch("reads b")
    assert watch.over() and len(said) == 1 and not together.Watch(None, said.append, lambda: now[0]).over()


@pytest.mark.parametrize("minutes, placed, b, c", [
    (.5, ["a"], "not done: the time was up, at the step: looks for the place of c on a", "not done: the time was up, at the step: looks for the place of c on a"),
    (1.5, ["a"], "not done: the time was up, at the step: lays b down on a", "looks through"), (2.5, ["a", "b"], None, "The time was up before it was looked at again"), (99, ["a", "b"], None, "looks through")])
def test_when_the_time_is_up_what_was_looked_at_again_stays(monkeypatch, minutes, placed, b, c):
    """b fits, c does not. A place is looked for in a minute: of b on a, of c on a, of b on c, and at last of c on both"""
    now, said = [0.], []
    scripted(monkeypatch, lambda a, b: BAD if b == "c" or a == "c" else GOOD, lambda a, b: GOOD)
    find = together.best
    monkeypatch.setattr(together, "best", lambda *a, **k: (now.append(now.pop() + 60), find(*a, **k))[1])
    units, rest = together.join([bare("a"), bare("b"), bare("c")], dict(a=KNOWN), watch=together.Watch(minutes, said.append, lambda: now[0]))
    why = {body.name: w for body, w, _ in rest}
    assert [u.body.name for u in units] == placed and (b is None or why["b"] == b) and c in why["c"]
    assert "    0 s  looks for the place of b on a" in said and (minutes < 99 or "The time was up" not in why["c"])


def test_when_the_time_is_up_what_was_spoken_against_stays_out(monkeypatch):
    """b fits a, d comes in the next round, and beside it b looks through walls. Then the time is up"""
    now = [0.]

    def finds(a, b):
        now[0] += (a, b) == ("a + d", "b")
        return GOOD if (a, b) in {("a", "b"), ("a + b", "d")} else BAD
    scripted(monkeypatch, finds, lambda a, b: GOOD)
    units, rest = together.join([bare("a"), bare("b"), bare("d")], dict(a=KNOWN), watch=together.Watch(1 / 60, lambda _: None, lambda: now[0]))
    assert [u.body.name for u in units] == ["a"] and "looks through" in dict((b.name, w) for b, w, _ in rest)["b"]
