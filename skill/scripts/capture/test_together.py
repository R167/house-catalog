"""together.py: walks are laid beside each other by what they saw of the same rooms, or are left out. `python -m pytest`, from skill/.

Feet, z up, a house of slabs half a foot thick, all 8 ft high:

    y 12 +-----------+----------+
         | hall      | study    |    the hall is x 0..14, y 0..12, the study x 14.5..26, y 0..10, with a door between them at y 3..6
         |           D          |    the hall has a cupboard in one corner and a low chest on one side, the study a cupboard
    y  0 +-----------+----------+
         | cellar, x 0..9, y -20..-12, touches nothing

A walk is a few looks around from where somebody stood. Where the walk began is made up in each test, and join has to find it again."""
import numpy as np
import pytest

import fusion
import made
import place as places
import roomcapture as rc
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


def walk(name, *eyes, at=places.Place(0, [0, 0, 0]), house=HOUSE, world=None):
    """Looks to eight sides from each eye, a little down, as seen by a phone that began at `at`"""
    level = lambda p: np.array([p[0], p[2], -p[1]]) * FT                   # the house in metres, y up, as the slabs are seen in
    boxes = [tuple(np.sort([level(a), level(b)], axis=0)) for a, b in house]
    maps = []
    for x, y in eyes:
        for turn in np.arange(8) * np.pi / 4 + .2:
            eye, to = np.array([x, y, 5.]), np.array([x + np.cos(turn), y + np.sin(turn), 4.7])
            z = made.seen(LENS, made.look(level(eye), level(to)), 96, 72, boxes)
            maps.append(fusion.Map(len(maps), rc.Camera(LENS, made.look(at.back(eye), at.back(to)), 96, 72), fusion.sure(z, np.full(z.shape, 2)), None))
    return together.Walk(name, name, world or name, maps)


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


def ran(walks, **placed):
    units, rest = together.join(walks, placed, say=lambda *_: None)
    return {w.name: p for u in units for w, p in u.places()}, {b.name: why for b, why in rest}, units


KNOWN = places.Place(0, [0, 0, 0])


def test_two_walks_that_overlap(first, second):
    at, rest, units = ran([first, second], first=KNOWN)
    assert not rest and off(at["second"], BEGAN) < .1 and off(at["first"], KNOWN) < 1e-9
    assert units[1].fit.share < .01 and units[1].fit.held > together.HELD


def test_without_a_known_place_the_largest_lies_along_the_axes(first):
    """its walls ran 33 degrees askew where it began"""
    at, rest, _ = ran([first, walk("large", (6, 6), (11, 5), (18, 5), at=BEGAN)])
    assert not rest and np.degrees(at["large"].turn) % 90 == pytest.approx(33, abs=.6)
    assert (np.degrees(at["large"].turn - at["first"].turn) - 33 + 180) % 360 - 180 == pytest.approx(0, abs=.5)


def test_a_walk_that_saw_nothing_of_the_others_is_left_out(first, second):
    at, rest, _ = ran([first, walk("cellar", (4, -16), at=BEGAN)], first=KNOWN)
    assert "cellar" not in at and "cellar" in rest


def test_one_world_goes_together(first, second):
    """the cellar has nothing in common with the hall, but it was walked in the same world as the study"""
    cellar, study = walk("cellar", (4, -16), at=BEGAN, world="w"), walk("study", (12, 4), (18, 5), at=BEGAN, world="w")
    at, rest, _ = ran([first, cellar, study], first=KNOWN)
    assert not rest and at["cellar"].turn == at["study"].turn and off(at["cellar"], BEGAN) < .1


def test_what_is_given_for_one_walk_holds_for_its_world(first):
    cellar, study = walk("cellar", (4, -16), at=BEGAN, world="w"), walk("study", (12, 4), (18, 5), at=BEGAN, world="w")
    at, rest, _ = ran([first, cellar, study], study=BEGAN)
    assert not rest and off(at["cellar"], BEGAN) < 1e-9 and off(at["first"], KNOWN) < .1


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
    ([(5000, 50, 40), (2600, 0, 40)], "another place"), ([(5000, 50, 40), (2400, 0, 40)], None), ([(5000, 50, 40), (2600, 400, 40)], None)])
def test_what_is_certain(fits, why):
    """agree, through, held of each place. 5000 and 200: 3.8 % looked through"""
    made_up = []
    for i, (agree, through, held) in enumerate(fits):
        f = object.__new__(together.Fit)
        f.agree, f.through, f.held, f.turn = agree, through, held, i * np.pi
        made_up.append(f)
    said = together.verdict(made_up)
    assert said is None if why is None else why in said


def test_what_a_placed_walk_says(first, second):
    cellar = together.alone(walk("cellar", (4, -16)))
    a = together.alone(first)
    assert together.said(together.Fit(a, cellar, 0, np.zeros(3)))[0] == "not seen by the placed walk"
    right, wrong = (together.said(together.Fit(a, together.alone(second), BEGAN.turn, BEGAN.move + [x, 0, 0]))[1] for x in (0, 3))
    assert right is None and "looks through" in wrong
