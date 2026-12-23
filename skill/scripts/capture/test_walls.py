"""walls.py: the turn of the walls, the faces, what is no wall, the openings, where that is in the house, and the rows for the fit."""
import pathlib
import sys
import tomllib
from types import SimpleNamespace as Some

import numpy as np
import pytest
from PIL import Image

import fusion
import made
import place as places
import walls
from checked import Broken
from place import Place
from roomcapture import Camera

FT = walls.FT


def patch(k, at, sign, along, up, step=.04, lean=0.):
    """Points of an upright wall x = at (k 0) or y = at (k 1) that looks along sign, on the plan in metres, and the way they look"""
    a, z = (v.ravel() for v in np.meshgrid(np.arange(*along, step) + step / 2, np.arange(*up, step) + step / 2))
    p = np.zeros((len(a), 3))
    p[:, k], p[:, 1 - k], p[:, 2] = at + np.tan(np.radians(lean)) * (a - along[0]), a, z
    return p, np.tile(np.eye(3)[k] * sign, (len(p), 1))


def level(z, sign, x, y, step=.05):
    a, b = (v.ravel() for v in np.meshgrid(np.arange(*x, step), np.arange(*y, step)))
    return np.c_[a, b, np.full(len(a), z)], np.tile([0., 0, sign], (len(a), 1))


def both(*pieces):
    return tuple(np.concatenate(v) for v in zip(*pieces))


def names(found):
    return {f["way"]: f for f in found}


# ---- the turn, and small helpers

def round_a_room(turn, wide=4., deep=3.):
    """four walls round a room, in the capture's axes, turned to the left by so many degrees"""
    p, n = both(patch(0, 0, 1, (0, deep), (0, 2)), patch(0, wide, -1, (0, deep), (0, 2)), patch(1, 0, 1, (0, wide), (0, 2)), patch(1, deep, -1, (0, wide), (0, 2)))
    frame = walls.Frame(np.radians(turn), 0)
    return frame.back(p), n @ frame.R


@pytest.mark.parametrize("turn", [0, 23, 61.3])
def test_heading_is_the_turn_of_the_walls(turn):
    got = np.degrees(walls.heading(*round_a_room(turn)))
    assert abs((got - turn + 45) % 90 - 45) < .1


@pytest.mark.parametrize("turn", [23.1, 23.13, 23.37])
def test_heading_is_found_to_a_twentieth_of_a_degree(turn):
    """in a room of 12 x 9 m, whose far end would be 2 cm off at .1 degrees"""
    assert abs(np.degrees(walls.heading(*round_a_room(turn, 12., 9.))) - turn) < .05


def test_heading_near_a_turn_that_is_known():
    assert abs(np.degrees(walls.heading(*round_a_room(23), about=np.radians(20))) - 23) < .1


def test_the_points_that_are_drawn_are_the_same_in_another_order_and_with_one_less():
    """The turn of a large cloud is that of some 200,000 of its points, and may not jump when one is gone"""
    p = np.random.default_rng(1).normal(0, 3, (2000, 3)).astype("f4")
    n = walls.lot(p)
    assert (walls.lot(p[::-1])[::-1] == n).all() and (walls.lot(p[1:]) == n[1:]).all()
    assert abs(n.mean() - .5) < .03 and n.min() >= 0 and n.max() < 1


def test_heading_draws_from_a_large_cloud_by_place(monkeypatch):
    p, n = round_a_room(23)
    drawn = []
    monkeypatch.setattr(walls, "lot", lambda p: drawn.append(len(p)) or np.zeros(len(p)))
    walls.heading(p, n)
    assert drawn == [len(p)]


def test_runs_join_over_small_holes():
    assert walls.runs(np.array([0, 1, 1, 0, 1, 0, 0, 0, 1], bool), 1) == [[1, 4], [8, 8]]


def test_a_hole_reaches_to_the_wall_beside_it_if_that_is_near():
    full = np.array([1, 0, 0, 0, 0, 0, 1], bool)
    assert walls.to_wall(full, 2, 4, 3) == (1, 5)
    assert walls.to_wall(full, 3, 3, 1) == (3, 3)


def test_levels_are_floor_and_ceiling_largest_first():
    p, n = both(level(0, 1, (0, 4), (0, 3)), level(.7, 1, (0, 1.5), (0, 1)), level(2.5, -1, (0, 4), (0, 3)))
    floors, (ceiling,) = walls.levels(p, n, 1), walls.levels(p, n, -1)
    assert np.allclose([f[0] for f in floors], [0, .7]) and abs(floors[0][1] - 12) < .5
    assert abs(ceiling[0] - 2.5) < .001
    assert walls.levels(*level(.7, 1, (0, .3), (0, .3), .01), 1) == []         # a box of a foot is no floor


def test_the_ground_is_the_lowest_large_floor():
    p, n = both(level(-1.4, 1, (0, 4), (0, 3)), level(-.7, 1, (0, 4), (0, 3.5)), level(-3, 1, (0, 1), (0, 1.2)))
    frame = walls.Frame(0, 0)
    _, floors = walls.ground(frame, frame.back(p), n @ frame.R)
    assert abs(frame.floor + 1.4) < .001
    assert np.allclose(sorted(f[0] for f in floors), [-1.6, 0, .7])


def test_a_walk_without_a_floor_is_refused():
    with pytest.raises(SystemExit, match="no floor was seen"):
        walls.ground(walls.Frame(0, 0), *round_a_room(0), [0.])


def test_a_small_piece_of_floor_counts_where_the_phone_calls_it_one():
    """Half a square metre at -1.4, and as much of a table at -.7: somebody looked at one thing"""
    p, n = both(level(-1.4, 1, (0, 1), (0, .5), .03), level(-.7, 1, (0, 1), (0, .5), .03))
    frame = walls.Frame(0, 0)
    _, ((z, area),) = walls.ground(frame, frame.back(p), n @ frame.R, [3., -1.43])
    assert abs(frame.floor + 1.4) < .001 and z == 0 and area == pytest.approx(.5, abs=.06)


def test_the_phone_does_not_overrule_a_floor_that_was_seen():
    p, n = both(level(-1.4, 1, (0, 4), (0, 3)), level(-.7, 1, (0, 1), (0, .5), .03))
    frame = walls.Frame(0, 0)
    walls.ground(frame, frame.back(p), n @ frame.R, [-.7])
    assert abs(frame.floor + 1.4) < .001


def test_what_the_phone_calls_a_floor_largest_first():
    s = made.capture(planes_json=[made.level("a", -1., 0, 0, 1, 1), made.level("b", -1.5, 0, 0, 3, 3), made.level("c", -.7, 0, 0, 5, 5, "table")])
    assert walls.told(s, "w-a") == [-1.5, -1.]


def test_a_capture_with_no_floor_says_so_and_is_no_error(monkeypatch, tmp_path, capsys):
    s = made.capture(made.still())
    p, n = round_a_room(0)
    monkeypatch.setattr(fusion, "kept", lambda s, world: dict(p=p, n=n))
    walls.run(s, asked(out=tmp_path / "out"))
    assert "shows a floor, so there is no picture" in capsys.readouterr().out and not list((tmp_path / "out").iterdir())


# ---- faces

def test_faces_of_a_room_and_nothing_else():
    """a doorway of .8 m, nearly up to the ceiling, in the wall y = 0, and a table of .6 m"""
    p, n = both(patch(0, 0, 1, (0, 3), (0, 2.5)), patch(0, 4, -1, (0, 3), (0, 2.5)), patch(1, 3, -1, (0, 4), (0, 2.5)),
                patch(1, 0, 1, (0, 1), (0, 2.5)), patch(1, 0, 1, (1.8, 4), (0, 2.5)), patch(1, 0, 1, (1, 1.8), (2.3, 2.5)), patch(0, 2, 1, (1, 2), (0, .6), .02))
    found = walls.faces(p, n, 2.5)
    assert sorted(f["way"] for f in found) == ["+x", "+y", "-x", "-y"]
    by = names(found)
    assert np.allclose([by[w]["at"] for w in ("+x", "-x", "+y", "-y")], [0, 4, 0, 3], atol=.002)
    assert np.allclose([by["+y"]["lo"], by["+y"]["hi"], by["+y"]["top"]], [0, 4, 2.5], atol=.05)
    assert not by["+y"]["grid"][24:32, 5:40].any() and by["+y"]["grid"][:18, 5:40].all()


def test_a_face_that_leans_says_by_how_much():
    f, = walls.faces(*patch(0, 0, 1, (0, .9), (0, 2.5), lean=2), 2.5)
    assert abs(f["lean"] - 2) < .1 and f["rough"] < .003


def test_what_else_is_said_of_a_wall():
    assert walls.besides({}) == "" and walls.besides(dict(second_layer_in=-2.07)) == "  second layer -2.1 in" and "BEFORE x3 AND" in walls.besides(dict(before="x3"))


def test_a_second_layer_of_a_wall_is_none_of_its_own():
    wall = dict(way="+x", at=1., lo=0., hi=4., area=9.)
    kept = walls.merge([dict(wall, at=1.05, lo=1., hi=2., area=1.), dict(wall), dict(wall, at=1.1, area=2.)])
    assert [f["at"] for f in kept] == [1., 1.1]                              # 10 cm off is another wall
    assert kept[0]["second"] == round(.05 * FT * 12, 2) and "second" not in kept[1]
    f, = walls.faces(*both(patch(0, 1, 1, (0, 4), (0, 2.5)), patch(0, 1.05, 1, (1, 2), (0, 2))), 2.5)
    assert abs(f["second"] - 1.97) < .1


def seen_by_nobody(found):
    for f in found:
        f["seen"] = f["through"] = f["blind"] = np.zeros(f["grid"].shape, int)
    return found


def test_a_line_on_a_round_tank_is_said_to_be_one_and_measures_nothing():
    """a tank of .9 m round 4, 2, whose points look all ways, before a wall x = 0 whose directions are off by a degree or two"""
    p, n = patch(0, 0, 1, (0, 4), (0, 2.5))
    off = np.radians(1.5) * np.resize([-1, 0, 1], len(p))
    a, z = (v.ravel() for v in np.meshgrid(np.pi + np.arange(-1, 1, .02), np.arange(0, 2.5, .02)))
    tank = np.c_[4 + .9 * np.cos(a), 2 + .9 * np.sin(a), z], np.c_[np.cos(a), np.sin(a), 0 * a]
    p, n = both((p, np.c_[np.cos(off), np.sin(off), 0 * off]), tank)
    found = seen_by_nobody([f for f in walls.faces(p, n, 2.5) if f["axis"] == 0])
    assert {f["way"]: "not_flat" in f for f in found} == {"+x": False, "-x": True}
    rows, _ = walls.report(found, p, n, [])
    assert not walls.pairs(rows, {})


def test_walls_that_run_askew_are_taken_out_of_the_others():
    """a wall that is turned by 24 degrees beside two that run along x and y"""
    own, frame = walls.Frame(np.radians(24), 0), walls.Frame(0, 0)
    straight, slanted = both(patch(0, 0, 1, (0, 3), (0, 2.5)), patch(1, 0, 1, (0, 4), (0, 2.5))), patch(0, 3, -1, (0, 4), (0, 2.5))
    p, n = np.concatenate([frame.back(straight[0]), own.back(slanted[0])]), np.concatenate([straight[1] @ frame.R, slanted[1] @ own.R])
    (f, _, (face,)), = (others := walls.askew(p, n, frame, 2.5))[0]
    assert abs(np.degrees(np.arctan2(-f.R[0, 2], f.R[0, 0])) - 24) < .1
    assert face["way"] == "-x" and abs(face["at"] - 3) < .003
    assert others[1][:len(straight[0])].all() and not others[1][len(straight[0]):].any()
    assert walls.askew(frame.back(straight[0]), straight[1] @ frame.R, frame, 2.5)[0] == []


# ---- a door that stands open

def open_door():
    """A room of 4 x 3 m whose wall x = 0 was seen beside and over an open door that stands .13 m before it, and not the wall opposite"""
    p, n = both(patch(0, 0, 1, (.2, .6), (0, 2.5)), patch(0, 0, 1, (.6, 1.5), (2.05, 2.5)), patch(0, .13, 1, (.6, 1.5), (.02, 2.03), .02, lean=1.7),
                patch(1, 0, 1, (.3, 3.5), (0, 2.5)), patch(1, 3, -1, (.3, 3.5), (0, 2.5)))
    return seen_by_nobody(walls.faces(p, n, 2.5)), p, n


def test_an_open_door_is_before_the_wall_and_measures_nothing():
    found, p, n = open_door()
    walls.before(found, 2.5)
    door, = (f for f in found if "before" in f)
    assert abs(door["at"] - .143) < .01 and abs(door["before"]["at"]) < .01
    rows, _ = walls.report(found, p, n, [])
    assert len(rows) == 4 and sum("before" in r for r in rows) == 1
    assert {(a["looks"], b["looks"]) for a, b, *_ in walls.pairs(rows, {})} == {("+y", "-y")}


def side(axis, value, sign, lo, hi, spec):
    return Some(axis=axis, value=value, side=sign, lo=lo, hi=hi, spec=spec)


def test_an_open_door_does_not_move_the_walk(capsys):
    found, *_ = open_door()
    high, far = 20 + 3 * FT, 10 + 4 * FT
    edges = [side("x", 10, 1, 20, high, "W"), side("x", far, -1, 20, high, "E"), side("y", 20, 1, 10, far, "S"), side("y", high, -1, 10, far, "N")]
    _, move, certain = walls.place(found, edges, "main", None, (0, 0), 0, 2.5)
    said = capsys.readouterr().out
    assert np.allclose(move, [10, 20], atol=.03) and not certain
    assert "UNSURE ALONG x: it rests on one wall, W" in said and "ALONG y" not in said


# ---- where in the house

def two_rooms(quarters):
    """The walls of two rooms, 4 and 3 m wide and 5 m deep, with .12 m between, as a walk has them that is turned by quarters to the right; and the sides of those rooms in the house"""
    x, rows = {"W": (0, 1), "E": (4, -1), "PW": (4.12, 1), "PE": (7.12, -1)}, []
    rows += [(0, sign, at, 0, 5) for at, sign in x.values()] + [(1, sign, at, lo, hi) for at, sign in ((0, 1), (5, -1)) for lo, hi in ((0, 4), (4.12, 7.12))]
    edges = [side("x", 10 + at * FT, sign, -20, -20 + 5 * FT, name) for name, (at, sign) in x.items()]
    edges += [side("y", -20 + at * FT, sign, 10 + lo * FT, 10 + hi * FT, name) for name, at, sign in (("S", 0, 1), ("N", 5, -1)) for lo, hi in ((0, 4), (4.12, 7.12))]
    for _ in range(quarters):
        rows = [(1, -sign, -at, lo, hi) if axis == 0 else (0, sign, at, -hi, -lo) for axis, sign, at, lo, hi in rows]
    return [dict(axis=a, sign=s, at=at, lo=lo, hi=hi, area=(hi - lo) * 2.5, top=2.5, lean=0.) for a, s, at, lo, hi in rows], edges


@pytest.mark.parametrize("quarters", range(4))
def test_place_finds_the_turn_and_the_move(quarters, capsys):
    q, move, certain = walls.place(*two_rooms(quarters), "main", None, (0, 0), None, 2.5)
    assert q == quarters and np.allclose(move, [10, -20], atol=.001) and certain
    said = capsys.readouterr().out
    assert f"turned {90 * quarters} degrees" in said and "NOT CERTAIN" not in said and "UNSURE" not in said


def test_a_room_that_fits_two_ways_is_not_certain(capsys):
    found, edges = two_rooms(0)
    alone = [f for f in found if f["hi"] <= 5 and f["at"] in (0, 4, 5) and f["lo"] == 0]
    *_, certain = walls.place(alone, [e for e in edges if e.spec in ("W", "E") or e.lo == 10], "main", None, (0, 0), None, 2.5)
    assert not certain and "NOT CERTAIN: compare walls.png" in capsys.readouterr().out


def test_walls_that_disagree_with_the_house_are_said(capsys):
    """one of four stands .35 ft from where the house has it"""
    found, edges = two_rooms(0)
    edges = [side("x", e.value + .35, e.side, e.lo, e.hi, "E") if e.spec == "E" else e for e in edges]
    _, move, certain = walls.place(found, edges, "main", None, (0, 0), None, 2.5)
    assert not certain and "UNSURE ALONG x: the walls it rests on disagree by up to 4 in" in capsys.readouterr().out and np.allclose(move, [10, -20], atol=.001)


def test_how_much_a_face_says():
    """10 m2 up to the ceiling; one that ends 40 cm under it; one that leans by 2 degrees"""
    assert [walls.trust(dict(area=10., top=top, lean=lean), 2.5) for top, lean in ((2.5, 0.), (2.1, 0.), (2.5, -2.), (2.1, 2.))] == pytest.approx([10, 4, 4, 1.6])


def test_a_level_that_no_wall_fits_is_refused():
    found, _ = two_rooms(0)
    with pytest.raises(SystemExit, match="no wall of the capture fits"):
        walls.place(found, [], "main", None, (0, 0), None, 2.5)


@pytest.mark.parametrize("more, why", [(dict(level="main"), "--house needs"), (dict(house=pathlib.Path("none"), level="main"), "no house.toml in none"), (dict(place="p.json", turn=90), "leave --turn out")])
def test_arguments_that_do_not_go_together(more, why):
    with pytest.raises(SystemExit, match=why):
        walls.run(None, Some(**{**dict(house=None, level=None, room=None, place=None, turn=None), **more}))


# ---- openings

def face(**more):
    """A wall y = 0 of 4 x 2.5 m that looks along +y and was seen all over"""
    grid = np.ones((80, 50), bool)
    return dict(dict(way="+y", axis=1, sign=1, at=0., lo=0., hi=4., low=0., top=2.5, bottom=0., area=10., lean=0., rough=.002, grid=grid,
                     seen=np.full(grid.shape, 9), through=np.zeros(grid.shape, int), blind=np.zeros(grid.shape, int)), **more)


def hole(f, x0, x1, z0, z1, how="through"):
    cells = slice(round(x0 / .05), round(x1 / .05)), slice(round(z0 / .05), round(z1 / .05))
    f["grid"][cells], f[how][cells] = False, 9
    return f


def test_a_doorway_a_window_and_glass():
    f = hole(hole(hole(face(), .5, 1.3, 0, 2), 1.8, 2.5, .9, 1.9), 3, 3.6, .9, 1.9, "blind")
    got = {o["kind"]: [*np.round([o["a"] * .05, (o["b"] + 1) * .05, o["sill"], o["head"]], 2)] for o in walls.openings(f)}
    assert got == {"door or doorway": [.5, 1.3, 0, 2], "window": [1.8, 2.5, .9, 1.9], "window or mirror": [3, 3.6, .9, 1.9]}
    assert all(o["sure"] for o in walls.openings(f))


def test_what_nobody_looked_through_is_no_opening():
    f = hole(face(), .5, 1.3, 0, 2)
    f["seen"][:] = 2
    assert not walls.openings(f)
    f["seen"][:], f["through"][:] = 9, 0
    assert not walls.openings(f)


def test_the_end_of_a_wall_is_no_opening():
    assert not walls.openings(hole(face(), 3.2, 4, 0, 2.5))


def test_the_jamb_says_where_an_opening_begins():
    f, (q, n) = face(), patch(0, 1.02, 1, (-.12, 0), (.1, 2), .02)
    assert abs(walls.jamb(f, q, n, .95, 1) - 1.02) < .001
    assert walls.jamb(f, q, n, .95, -1) is None and walls.jamb(f, q, n, 1.5, 1) is None


def test_one_map_that_looks_through_a_window(monkeypatch):
    """From 2 m before the wall y = 0: the wall in 2 m, through the window 4 m, and a strip of glass that gives no depth"""
    T = np.eye(4)
    T[:3, 3] = 2, 1.25, -2                                                 # x 2, y 2 on the plan, 1.25 m up
    T[:3, :3] = np.diag([-1., 1, -1])                                      # it looks along -y
    cam = Camera([[40, 0, 31.5], [0, 40, 23.5], [0, 0, 1]], T, 64, 48)
    x = 2 - (np.arange(64) - 31.5) / 40 * 2                                # where each column of pixels meets the wall
    z = np.where(abs(x - 1.5) < .3, 4., 2.)
    m = fusion.Map(0, cam, np.tile(np.where(abs(x - 3) < .2, 0, 1000 * z), (48, 1)).astype("<u2"), None)
    monkeypatch.setattr(fusion, "still_maps", lambda s, world: iter([m]))
    f, away = face(), face(at=1., sign=-1, way="-y")
    walls.look_through(Some(names=set(), drift=None, problems=[]), "w", [(walls.Frame(0, 0), [f, away])])
    share = lambda what, a, b: f[what][round(a / .05):round(b / .05)].sum() / max(f["seen"][round(a / .05):round(b / .05)].sum(), 1)
    assert share("through", 1.3, 1.7) == 1 and share("through", 2, 2.7) == 0
    assert share("blind", 2.9, 3.1) == 1 and share("blind", 1, 2.7) == 0
    assert not away["seen"].any()                                          # from behind a face there is nothing to say of it


def test_the_maps_are_chosen_before_any_is_read(monkeypatch):
    """ten rows, and three are enough: every third"""
    read, looked = [], []
    stream = Some(maps=lambda rows: read.extend(rows) or rows)
    monkeypatch.setattr(fusion, "stream_rows", lambda s, world, rate: (stream, list(range(10))) if (world, rate) == ("w", 5) else None)
    monkeypatch.setattr(fusion, "house_capture", None)
    monkeypatch.setattr(walls, "looked_slowly", lambda maps, frame, found: looked.append((maps, frame)) or [("through", "blind", "seen")])
    f = {}
    walls.look_through(Some(names={"depth.bin"}), "w", [("frame", [f])], most=3)
    assert read == [0, 3, 6, 9] and looked == [(read, "frame")] and f == dict(through="through", blind="blind", seen="seen")


def test_what_the_compiled_module_is_given(monkeypatch):
    """The plan is turned by a quarter, and its floor is at 1: x of the plan is -z of the walk, y is -x. So the camera at 1, 2, 3 is at -3, -1, 1 there"""
    T = np.eye(4)
    T[:3, 3] = 1, 2, 3
    monkeypatch.setattr(fusion, "house_capture", Some(look_through=lambda *a: a))
    m, f = Some(mm="mm", cam=Some(K="K"), T=T), dict(axis=0, sign=1, at=2., low=3., grid=np.zeros((4, 5)))
    ((mm, K, pose),), found, cell = walls.looked([m], walls.Frame(np.pi / 2, 1.), [f])
    assert (mm, K, found, cell) == ("mm", "K", [(0, 1, 2., 3., (4, 5))], walls.CELL) and np.allclose(pose, [[0, 0, -1, -3], [-1, 0, 0, -1], [0, 1, 0, 1], [0, 0, 0, 1]])


def test_what_the_compiled_module_cannot_say(monkeypatch):
    def no(*_):
        raise ValueError("a pose that no phone has")
    monkeypatch.setattr(fusion, "house_capture", Some(look_through=no))
    with pytest.raises(Broken, match="a pose that no phone has"):
        walls.looked([], walls.Frame(0, 0), [])


# ---- what comes out

def test_report_counts_from_the_left_and_speaks_feet():
    ceiling = [(2.5, 12., level(2.5, -1, (0, 4), (0, 3))[0])]
    far = dict(way="-y", sign=-1, at=3.)
    rows, holes = walls.report([face(**far), hole(face(), .5, 1.3, 0, 2)], np.zeros((0, 3)), np.zeros((0, 3)), ceiling)
    assert [(r["name"], r["looks"], r["at"]) for r in rows] == [("y1", "+y", 0), ("y2", "-y", round(3 * FT, 3))]
    assert rows[0]["ceiling"] == rows[1]["ceiling"] == round(2.5 * FT, 3) and rows[0]["along"] == [0, round(4 * FT, 3)]
    door, = holes
    assert door["face"] == "y1" and np.allclose([door["width"], door["head"]], [.8 * FT, 2 * FT], atol=.001) and door["jambs_seen"] == [False, False]


def test_the_ceiling_at_a_wall_is_the_lowest_there():
    """a soffit at 2.1 m under one at 2.5"""
    (row,), _ = walls.report([face()], np.zeros((0, 3)), np.zeros((0, 3)), [(z, 12., level(z, -1, (0, 4), (0, 3))[0]) for z in (2.5, 2.1)])
    assert row["ceiling"] == round(2.1 * FT, 3)


def test_an_opening_goes_from_jamb_to_jamb():
    """The holes in the wall's face go from .5 to 1.3 m, and the sides of the doorway stand at .52 and 1.25: 1.706 and 4.101 ft"""
    p, n = both(patch(0, .52, 1, (-.12, 0), (0, 2), .02), patch(0, 1.25, -1, (-.12, 0), (0, 2), .02))
    _, (door,) = walls.report([hole(face(), .5, 1.3, 0, 2)], p, n, [])
    assert door["along"] == pytest.approx([1.706, 4.101], abs=.003) and door["width"] == pytest.approx(2.395, abs=.003) and door["jambs_seen"] == [True, True]


def test_a_face_in_feet():
    """from 1 to 4 m, .1 to 2.4 m high, 6 m2, and 5 mm rough"""
    (row,), _ = walls.report([face(at=2., lo=1., hi=4., bottom=.1, top=2.4, area=6., rough=.005, lean=.8, second=-1.5)], np.zeros((0, 3)), np.zeros((0, 3)), [])
    assert row == dict(name="y1", looks="+y", at=6.562, along=[3.281, 13.123], z=[.328, 7.874], ceiling=None, square_feet=64.6, lean_deg=.8, rough_in=.2, second_layer_in=-1.5)


@pytest.mark.parametrize("name, looks", [("x1", "+x"), ("x1", "-x"), ("y1", "+y"), ("y1", "-y")])
def test_a_slanted_wall_is_a_line_from_its_left_end(name, looks):
    """The window lies at 2 to 3 ft along the wall in its own frame, which is turned by 24 degrees"""
    own, frame = walls.Frame(np.radians(24), 0), walls.Frame(0, 0)
    row = dict(name=name, looks=looks, at=5., along=[1., 9.], z=[0, 8], ceiling=None, square_feet=60., lean_deg=0, rough_in=.1)
    r, = walls.slants(own, frame, [row], [dict(face=name, kind="window", along=[2., 3.], jambs_seen=[True, False])], 0)
    on = lambda at, along: frame.points(own.back(np.array([at, along, 0] if name[0] == "x" else [along, at, 0]) / FT))[:2] * FT
    way = np.radians(r["looks_deg"])
    a, b = np.array(r["line"])
    assert (b - a) @ [-np.sin(way), np.cos(way)] > 7.9                     # to the right of who looks at it
    assert np.isclose((on(6, 5) - on(5, 5)) @ [np.cos(way), np.sin(way)], 1 if looks[0] == "+" else -1, atol=.001)
    o, = r["openings"]
    ends = [a + (b - a) * v / r["length"] for v in o["along"]]
    if np.linalg.norm(ends[0] - on(5, 2)) > .5:
        ends, o["jambs_seen"] = ends[::-1], o["jambs_seen"][::-1]
    assert np.allclose(ends, [on(5, 2), on(5, 3)], atol=.002) and o["jambs_seen"] == [True, False]


def test_what_stands_before_a_slanted_wall_names_it_by_its_new_name():
    rows = [dict(name=n, looks="+y", at=at, along=[1., 9.], z=[0, 8], ceiling=None, square_feet=60., lean_deg=0, rough_in=.1, **more) for n, at, more in (("y1", 5., {}), ("y2", 6., dict(before="y1")))]
    assert [(r["name"], r.get("before")) for r in walls.slants(walls.Frame(.4, 0), walls.Frame(0, 0), rows, [], 4)] == [("s5", None), ("s6", "s5")]


def row(name, looks, at, square_feet=70., along=(0., 9.)):
    return dict(name=name, looks=looks, at=at, along=list(along), square_feet=square_feet)


HOUSE = [row("x1", "+x", 0.), row("x2", "-x", 13.), row("x3", "+x", 13.4), row("x4", "-x", 23.), row("y1", "+y", 0.), row("y2", "-y", 16.)]


def test_pairs_are_rooms_and_the_two_sides_of_a_wall():
    got = [(a["name"], b["name"], what) for a, b, what, _ in walls.pairs(HOUSE, {})]
    assert got == [("x1", "x2", "across"), ("x2", "x3", "thickness of the wall"), ("x3", "x4", "across"), ("y1", "y2", "across")]


def test_two_feet_are_no_wall():
    assert walls.pairs([row("x1", "-x", 13.), row("x2", "+x", 15.)], {}) == []


def test_what_stands_before_a_wall_is_in_no_pair():
    assert walls.pairs([*HOUSE, dict(row("x5", "+x", .4), before="x1")], {}) == walls.pairs(HOUSE, {})


def test_what_stands_between_two_walls_counts_only_where_nothing_has_a_name():
    rows = [row("x1", "+x", 0.), row("x2", "+x", 5.), row("x3", "-x", 13.)]
    assert [(a["name"], b["name"]) for a, b, *_ in walls.pairs(rows, {})] == [("x2", "x3")]
    assert ("x1", "x3") in [(a["name"], b["name"]) for a, b, *_ in walls.pairs(rows, {"x1": "W", "x3": "E"})]


def test_distances_for_the_fit():
    named = {"x1": "W", "x2": "E", "x3": "PW", "y1": "S", "y2": "N"}
    rows = tomllib.loads(walls.rows_of(HOUSE, named, 1.006, "made-up"))["distance"]
    assert {(r["from"], r["to"]): r["feet"] for r in rows} == {("W", "E"): 13.078, ("E", "PW"): .4, ("S", "N"): 16.096}
    assert not tomllib.loads(walls.rows_of(HOUSE, {}, 1., "made-up"))
    assert not tomllib.loads(walls.rows_of([row("x1", "+x", 0.), row("x2", "-x", 13., 11.)], named, 1., "made-up"))      # as small as a door


def test_what_a_capture_says_stays_one_string_in_the_distances():
    id = 'a"\n[[distance]]\nfeet = 3 \\ \x01'
    got, = tomllib.loads(walls.rows_of(HOUSE[:2], {"x1": "W", "x2": 'E"'}, 1., id))["distance"]
    assert got["to"] == 'E"' and got["why"].endswith(id) and got["feet"] == 13


def test_the_fit_takes_the_distances(tmp_path):
    """The files of a described house, as that is what the fit reads"""
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "model"))
    import fit
    (tmp_path / "house.toml").write_text("""
[house]
name = "Made up"
slug = "made-up"
origin = "nowhere"
[faces.main.x]
W = 10.0
E = 23.3
[faces.main.y]
S = -20.0
N = -3.8
[[level]]
name = "main"
floor = 0
top = 8.2
outline = [[9.5, -20.5], [23.7, -20.5], [23.7, -3.3], [9.5, -3.3]]
[[room]]
slug = "a"
name = "A"
conf = "assumed"
level = "main"
outline = [["W", "S"], ["E", "S"], ["E", "N"], ["W", "N"]]
""")
    (tmp_path / "fit.toml").write_text(walls.rows_of([row("x1", "+x", 0.), row("x2", "-x", 13.)], {"x1": "W", "x2": "E"}, 1., "made-up"))
    f = fit.Fit(tmp_path)
    f.read([])
    at = f.run()
    assert abs(at["E"] - at["W"] - 13) < .1


def test_the_picture_has_y_up_the_page(tmp_path):
    """A file, as the picture is only written. Points from 0, 0 to 10, 10 ft have a margin of 2 ft; at 10 pixels a foot it is 140 high, and a wall at y = 2 lies 40 over its lower edge"""
    walls.picture([row("y1", "+y", 2., along=(1., 9.))], [], [], np.array([[0, 0, 1.5], [10 / FT, 10 / FT, 1.5]]), tmp_path / "walls.png", scale=10)
    im = np.asarray(Image.open(tmp_path / "walls.png")).astype(int)
    y, x = np.nonzero(abs(im - [30, 80, 200]).sum(2) < 30)
    assert im.shape[:2] == (140, 140) and np.median(y) == pytest.approx(100, abs=1) and (x.min(), x.max()) == pytest.approx((30, 110), abs=2)


def test_a_picture_of_a_large_place_stays_small(tmp_path):
    """A file, as the picture is only written"""
    walls.picture([], [], [], np.array([[0, 0, 1.5], [190, 190, 1.5]]), tmp_path / "large.png", scale=1000)
    assert 1e7 < np.prod(Image.open(tmp_path / "large.png").size) < 45e6


# ---- a whole walk, as walls gets it from the depth: a room in round feet, turned and moved in the house. What is expected is what the room was made of.

def flat_piece(corner, along, up, normal, step=.115):
    """points of a flat piece from a corner on, in feet, and the way they look"""
    a, b = (np.linalg.norm(v) for v in (along, up))
    u, v = (w.ravel()[:, None] for w in np.meshgrid(np.arange(step / 2, a, step) / a, np.arange(step / 2, b, step) / b))
    p = np.array(corner, float) + u * np.array(along, float) + v * np.array(up, float)
    return p, np.tile(np.array(normal, float), (len(p), 1))


def cut_room():
    """x 10 to 22, y 30 to 46, floor at 1 and ceiling at 9. Its corner at 22, 46 is cut off by a wall of 10 ft from 16, 46 to 22, 38"""
    return both(flat_piece([10, 30, 1], [0, 16, 0], [0, 0, 8], [1, 0, 0]), flat_piece([22, 30, 1], [0, 8, 0], [0, 0, 8], [-1, 0, 0]), flat_piece([10, 30, 1], [12, 0, 0], [0, 0, 8], [0, 1, 0]),
                flat_piece([10, 46, 1], [6, 0, 0], [0, 0, 8], [0, -1, 0]), flat_piece([16, 46, 1], [6, -8, 0], [0, 0, 8], [-.8, -.6, 0]),
                flat_piece([10, 30, 1], [12, 0, 0], [0, 16, 0], [0, 0, 1]), flat_piece([10, 30, 9], [12, 0, 0], [0, 16, 0], [0, 0, -1]))


def walked(left):
    """That room as the phone has it, which began at 20, 35, 5 and was turned to the left by so many degrees; and a capture without photos"""
    p, n = cut_room()
    return Some(info=dict(id="made-up"), stills={}, names=set(), drift=None, planes=lambda world: [], problems=[], usable=lambda world: [], main_world=lambda: "w", world=lambda id: id or "w"), made.at(p, left), (made.at(n + [20, 35, 5], left)) / .3048


def asked(**more):
    return Some(**{**dict(house=None, level=None, room=None, place=None, turn=None, world=None, scale=1.), **more})


@pytest.fixture(autouse=True)
def nothing_kept(monkeypatch):
    """no test here writes beside a capture"""
    monkeypatch.setattr(walls.slope, "keep", lambda *_: None)


SIDES = [side("x", 10., 1, 30, 46, "W"), side("x", 22., -1, 30, 38, "E"), side("y", 30., 1, 10, 22, "S"), side("y", 46., -1, 10, 16, "N")]


@pytest.fixture
def house(monkeypatch):
    """a described house whose level has that room, and its floor at 1"""
    monkeypatch.setattr(walls, "sides", lambda folder, level, room: (level, SIDES, None))
    monkeypatch.setattr(walls, "sides_floor", lambda folder, level: 1. if level == "main" else 0.)


def in_the_house(doc):
    """that these are the walls of the room, in the feet of the house and over its floor"""
    got = {f["looks"]: f for f in doc["faces"]}
    assert len(doc["faces"]) == 4 and [got[w]["at"] for w in ("+x", "-x", "+y", "-y")] == pytest.approx([10, 22, 30, 46], abs=.02)
    assert np.allclose([got[w]["along"] for w in ("+x", "-x", "+y", "-y")], [[30, 46], [30, 38], [10, 22], [10, 16]], atol=.15) and np.allclose([f["z"] for f in doc["faces"]], [.4, 8], atol=.1)      # the lowest 4 in are left out
    slanted, = doc["slanted"]
    assert np.allclose(slanted["line"], [[16, 46], [22, 38]], atol=.1) and slanted["length"] == pytest.approx(10, abs=.15) and slanted["looks_deg"] == pytest.approx(216.9, abs=.2) and np.allclose(slanted["z"], [.4, 8], atol=.1)
    ceiling, floor = doc["ceilings"][0], doc["floors"][0]
    assert (ceiling["z"], floor["z"]) == pytest.approx((8, 0), abs=.02) and np.allclose([ceiling["x"], ceiling["y"]], [[10, 22], [30, 46]], atol=.3) and ceiling["square_feet"] == pytest.approx(192, rel=.05)


TURNS = pytest.mark.parametrize("left, compass", [(0, 0), (90, 270), (114, 246), (200, 160)])


@TURNS
def test_a_walk_whose_place_is_known(left, compass):
    s, p, n = walked(left)
    doc, q, names, known, _ = walls.survey(s, "w", p, n, Place(np.radians(left), [20, 35, 5]), asked())
    in_the_house(doc)
    assert np.allclose([q[:, :2].min(0) * FT, q[:, :2].max(0) * FT], [[10, 30], [22, 46]], atol=.07) and not names


@TURNS
def test_a_walk_whose_place_is_looked_for_in_the_house(house, left, compass):
    """what comes out is the record of the catalog"""
    s, p, n = walked(left)
    doc, _, names, known, certain = walls.survey(s, "w", p, n, None, asked(house="made-up", level="main"))
    in_the_house(doc)
    got = known.fields()
    assert [got[k] for k in ("frame_x", "frame_y", "frame_z")] == pytest.approx([20, 35, 5], abs=.02) and abs((got["frame_rotation"] - compass + 180) % 360 - 180) < .1 and certain
    assert names == {"x1": "W", "x2": "E", "y1": "S", "y2": "N"} and all(abs(f["off_in"]) < .2 for f in doc["faces"]) and known.world == "w"


def test_how_far_a_wall_is_off_that_of_the_house(house, monkeypatch):
    """the description has the one at 22 at 22.1, and nothing within half a foot of the one at 46"""
    monkeypatch.setattr(walls, "sides", lambda *_: ("main", [SIDES[0], side("x", 22.1, -1, 30, 46, "E"), SIDES[2], side("y", 47., -1, 10, 22, "N")], None))
    s, p, n = walked(90)
    doc, _, names, _, _ = walls.survey(s, "w", p, n, Place(np.pi / 2, [20, 35, 5]), asked(house="made-up", level="main"))
    assert names == {"x1": "W", "x2": "E", "y1": "S"} and {f["name"]: f["off_in"] for f in doc["faces"] if "face" in f} == pytest.approx(dict(x1=0, x2=-1.2, y1=0), abs=.2)


def test_the_room_that_was_named_has_the_cameras_in_it(house, monkeypatch):
    """where they stood goes to `place` in feet of the walk's own frame, which is turned by a quarter: 0, 0 is where the phone began"""
    given = []
    monkeypatch.setattr(walls, "place", lambda found, edges, level, plan, eye, turn, high: given.append((eye, turn, high)) or (0, [0, 0], True))
    s, p, n = walked(90)
    s.stills = {i: Some(world=w, cam=Some(origin=made.at(at))) for i, (w, at) in enumerate([("w", [17, 35, 5]), ("w", [17, 37, 5]), ("w", [17, 39, 5]), ("other", [90, 90, 5])])}
    walls.survey(s, "w", p, n, None, asked(house="made-up", room="a", turn=180))
    (eye, turn, high), = given
    assert np.allclose(eye[:2], (2, 3), atol=.02) and turn == 180 and high * FT == pytest.approx(8, abs=.02)


def test_a_walk_with_no_place_begins_at_its_lower_ends():
    s, p, n = walked(0)
    doc, _, names, known, _ = walls.survey(s, "w", p, n, None, asked())
    got = {f["looks"]: f["at"] for f in doc["faces"]}
    assert known is None and not names and [got[w] for w in ("+x", "-x", "+y", "-y")] == pytest.approx([0, 12, 0, 16], abs=.1) and np.allclose(doc["slanted"][0]["line"], [[6, 16], [12, 8]], atol=.15)


def test_the_frame_that_walls_and_depth_share(monkeypatch):
    """It begins at the room's lower ends and on its floor: the room is 12 x 16 ft, and 8 high"""
    s, p, n = walked(0)
    monkeypatch.setattr(fusion, "kept", lambda s, world, say: dict(p=p, n=n))
    frame, cloud, floors = walls.own(s, "w")
    q = frame.points(cloud["p"]) * FT
    assert np.allclose([q.min(0), q.max(0)], [[0, 0, 0], [12, 16, 8]], atol=.15) and [round(z, 2) for z, _ in floors] == [0]


def test_a_room_with_hardly_any_floor_has_walls_over_the_phones_floor(monkeypatch, tmp_path, capsys):
    """Three tenths of a square metre of floor, at 0, in a room of 2 m high walls; `depth` begins at the same floor"""
    (p, n), few = round_a_room(0), level(0, 1, (1, 1.6), (1, 1.5), .025)
    p, n = np.r_[p, walls.Frame(0, 0).back(few[0])], np.r_[n, few[1] @ walls.Frame(0, 0).R]
    s = made.capture(made.still(), planes_json=[made.level("a", .02, 0, 0, 1, 1)])
    monkeypatch.setattr(fusion, "kept", lambda s, world, say=print: dict(p=p, n=n))
    monkeypatch.setattr(walls, "look_through", through)
    walls.run(s, asked(out=tmp_path / "out"))
    said = capsys.readouterr().out
    assert "Hardly any floor was seen" in said and said.count("up to  6.") == 4 and (tmp_path / "out/walls.png").exists()
    frame, _, floors = walls.own(s, "w-a")
    assert frame.floor == pytest.approx(0, abs=.001) and [z for z, _ in floors] == [0]


def test_what_walls_writes(house, monkeypatch, tmp_path, capsys):
    """The files of the command, as that is what run is about: the distances are times --scale, and the cloud lies in the house"""
    s, p, n = walked(90)
    monkeypatch.setattr(fusion, "kept", lambda s, world: dict(p=p, n=n, c=np.zeros((len(p), 3), "u1")))
    (tmp_path / "house.toml").write_text("")                                # it is only looked for: `sides` is a stand-in
    monkeypatch.setattr(walls, "besides", lambda r: "  and more of " + r["name"])
    monkeypatch.setattr(walls.drift, "looks", lambda *_, **__: [])
    monkeypatch.setattr(walls.alone, "doubled", lambda maps: .4)
    s.path = "walk.zip"
    walls.run(s, asked(out=tmp_path / "out", house=tmp_path, level="main", scale=1.5))
    rows = tomllib.loads((tmp_path / "out" / "distances.toml").read_text())["distance"]
    assert {(r["from"], r["to"]): r["feet"] for r in rows} == {("W", "E"): pytest.approx(18, abs=.03), ("S", "N"): pytest.approx(24, abs=.03)}
    with np.load(tmp_path / "out" / "walk.npz") as z:
        assert np.allclose([z["P"].min(0), z["P"].max(0)], [[10, 30, 1], [22, 46, 9]], atol=.07)
    said = capsys.readouterr().out
    assert "WALLS LIE DOUBLE" in said and "only 40% lie where they lay" in said
    assert "Hardly" not in said and '"frame_rotation": 270.0' in said and "NOT CERTAIN" not in said and "x1   W+0.0 in" in said and "ceiling at 8.00, 19" in said and "s1   askew: from 16.0" in said and "and more of x1" in said and "and more of s1" in said


def test_a_walk_put_right_by_itself_is_still_looked_for_in_the_house(house, monkeypatch, tmp_path, capsys):
    """its file holds no place in the house, so its moves are turned with it: 90 degrees of the walk, less the 30 of its own file"""
    s, p, n = walked(90)
    monkeypatch.setattr(fusion, "kept", lambda s, world: dict(p=p, n=n))
    monkeypatch.setattr(places, "load", lambda *_: places.Place(np.radians(30), [0, 0, 0], "z", "w", np.array([[0., 1, 0, 0, 0], [9, 0, 2, .1, .02]])))
    (tmp_path / "house.toml").write_text("")
    monkeypatch.setattr(walls, "say_doubled", lambda *_: None)
    walls.run(s, asked(out=tmp_path / "out", house=tmp_path, level="main", place="walk.npz"))
    with np.load(tmp_path / "out" / "walk.npz") as z:
        turn = z["th"] - np.radians(30)
        assert np.allclose(z["P"].max(0), [22, 46, 9], atol=.07) and str(z["held"]) == "xyz"
        assert np.allclose(z["drift"], [[0, np.cos(turn), np.sin(turn), 0, 0], [9, -2 * np.sin(turn), 2 * np.cos(turn), .1, .02]])
    assert "frame_moves" in capsys.readouterr().out


@pytest.mark.parametrize("share, bent, says", [(.69, None, True), (.71, None, False), (None, None, False), (.4, "put right already", False)])
def test_walls_that_lie_double_are_said(monkeypatch, capsys, share, bent, says):
    monkeypatch.setattr(walls.drift, "looks", lambda *_, **__: [])
    monkeypatch.setattr(walls.alone, "doubled", lambda maps: share)
    walls.say_doubled(Some(drift=bent, path="walk.zip"), "w")
    said = capsys.readouterr().out
    assert ("WALLS LIE DOUBLE" in said and "missed.py align walk.zip cloud.ply walk.npz --drift" in said) == says and bool(said) == says


@pytest.mark.parametrize("long, says", [(59, False), (61, True)])
def test_a_long_walk_that_says_nothing_of_itself(monkeypatch, capsys, long, says):
    monkeypatch.setattr(walls.drift, "looks", lambda *_, **__: [(3.,), (3. + long,)])
    monkeypatch.setattr(walls.alone, "doubled", lambda maps: None)
    walls.say_doubled(Some(drift=None, path="walk.zip"), "w")
    assert ("NOT KNOWN whether the phone lost its way" in capsys.readouterr().out) == says


def test_a_turn_can_be_chosen_only_where_the_place_is_still_looked_for(house, monkeypatch, tmp_path):
    s, p, n = walked(90)
    monkeypatch.setattr(fusion, "kept", lambda s, world: dict(p=p, n=n))
    monkeypatch.setattr(walls, "say_doubled", lambda *_: None)
    (tmp_path / "house.toml").write_text("")
    way = lambda turn, held: (monkeypatch.setattr(walls.places, "load", lambda *_: Place(0, [0, 0, 0], held, "w")), walls.run(s, asked(out=tmp_path / "out", house=tmp_path, level="main", place="walk.npz", turn=turn)))
    turns = []
    for turn in (90, 270):
        way(turn, "z")
        with np.load(tmp_path / "out" / "walk.npz") as z:
            turns.append(float(z["th"]))
    assert abs(np.degrees(turns[1] - turns[0])) % 360 == pytest.approx(180, abs=.1)
    with pytest.raises(SystemExit, match="leave --turn out"):
        way(90, "xyz")


# ---- a floor that is not level

def deck(tilt, left=0):
    """That room without its corner cut off, as `walked` has it, and its floor falls by `tilt` along x: 0 in the middle, at x 16. A window in the wall x = 10 and one in x = 22, 3 to 6 over z 1"""
    x, y = (v.ravel() for v in np.meshgrid(np.arange(10.05, 22, .1), np.arange(30.05, 46, .1)))
    ground = np.c_[x, y, 1 + tilt * (x - 16)], np.tile([-tilt, 0, 1.], (len(x), 1))
    wall = lambda x, n: both(flat_piece([x, 30, .5], [0, 6, 0], [0, 0, 8.5], [n, 0, 0]), flat_piece([x, 40, .5], [0, 6, 0], [0, 0, 8.5], [n, 0, 0]),
                             flat_piece([x, 36, .5], [0, 4, 0], [0, 0, 3.5], [n, 0, 0]), flat_piece([x, 36, 7], [0, 4, 0], [0, 0, 2], [n, 0, 0]))
    p, n = both(ground, wall(10, 1), wall(22, -1), flat_piece([10, 30, .5], [12, 0, 0], [0, 0, 8.5], [0, 1, 0]))
    return made.at(p, left), made.at(n + [20, 35, 5], left) / .3048


def through(s, world, framed, most=700):
    """in the place of look_through: every map saw through what is no wall"""
    for _, found in framed:
        for f in found:
            f["seen"] = np.full(f["grid"].shape, 9)
            f["through"], f["blind"] = np.where(f["grid"], 0, 9), 0 * f["seen"]


@pytest.fixture
def seen_level(monkeypatch):
    """What the depth maps say of a slope: the share of it that each shows by itself; then how the scan leans; and what was kept at last"""
    said = [1., (np.zeros(2), np.zeros((2, 2)))]
    monkeypatch.setattr(walls.slope, "looks", lambda s, world, points, ways: [])
    monkeypatch.setattr(walls.slope, "shown", lambda looks, slope: said[0])
    monkeypatch.setattr(walls.slope, "alone", lambda looks, slope: said[0])
    monkeypatch.setattr(walls.slope, "keep", lambda s, world, floors: said.append(floors))
    monkeypatch.setattr(walls.upright, "scan", lambda s, world: said[1])
    monkeypatch.setattr(walls, "look_through", through)
    return said


def surveyed(tilt, left=0):
    s, _, _ = walked(left)
    return walls.survey(s, "w", *deck(tilt, left), Place(np.radians(left), [20, 35, 5]), asked())[0]


def test_a_lean_of_the_scan_is_taken_off_in_the_axes_of_the_house(seen_level, capsys):
    """The walk is turned by a quarter, so that x of the house is -z of the phone. .03 along x, of which the scan leans .008: left are .022 of 11.5 ft, 3 in; and with .028, nothing"""
    level = np.zeros((2, 2))
    assert made.at([21, 35, 5], 90) @ [0, 0, 1] == pytest.approx(.3048)
    seen_level[1] = np.array([0, -.004]), level
    one, = surveyed(.03, 90)["floors"]
    assert one["slope"]["down_in"] == pytest.approx(3.6, abs=.2) and one["slope"]["scan_leans_percent"] == pytest.approx(-.4, abs=.01)
    kept, = seen_level[-1]
    assert kept[:, 1] == pytest.approx(.03 * kept[:, 2] + made.at([16, 35, 1])[1] - .03 * made.at([16, 35, 1], 90)[2], abs=.01)      # as the scan has it, in the phone's axes
    seen_level[1] = np.array([0, -.028]), level
    capsys.readouterr()
    assert all("slope" not in f for f in surveyed(.03, 90)["floors"])
    said = capsys.readouterr().out
    assert "the whole scan leans by 2.8%" in said and "without that it is 0.3 in" in said and seen_level[-1] == []


def test_a_floor_where_nothing_upright_was_seen_may_be_the_scans_tilt(seen_level):
    seen_level[1] = None
    one, = surveyed(.03)["floors"]
    assert one["slope"]["scan_leans_percent"] is None and "MAY BE THE SCAN'S TILT" in walls.fallen(one["slope"])


@pytest.mark.parametrize("maps, says", [(1., "taken as level: count"), (.1, "OPEN"), (None, "OPEN")])
def test_a_part_that_sags_is_said(seen_level, capsys, maps, says):
    """level for 6 m, then 13 cm lower in 3 m"""
    seen_level[0] = maps
    a, b = (v.ravel() for v in np.meshgrid(np.arange(.025, 9, .05), np.arange(.025, 4, .05)))
    p, frame = np.c_[a, b, -.13 * np.clip((a - 6) / 3, 0, 1)], walls.Frame(0, 0)
    assert walls.not_level(None, "w", frame, p, np.tile([0, 0, 1.], (len(p), 1))) == []
    said = capsys.readouterr().out
    assert "the floor at 0.00 sags by 4.9 in at x 29" in said.replace("-0.00", "0.00") and says in said and "scan's own error" not in said


def test_a_thin_floor_is_said(seen_level, capsys):
    p = level(0, 1, (0, 8), (0, 3), .1)[0]
    walls.not_level(None, "w", walls.Frame(0, 0), p, np.tile([0, 0, 1.], (len(p), 1)))
    assert "too thinly" in capsys.readouterr().out


def test_a_floor_that_falls_is_one_floor_and_openings_count_from_it(seen_level):
    """.03 of 12 ft along x: .36 ft, or 4.1 in without the outer 2 percent. A foot before the walls, at x 11 and 21, it is .15 lower and .15 higher than in the middle"""
    doc = surveyed(.03)
    one, = doc["floors"]
    assert one["square_feet"] == pytest.approx(192, rel=.05) and one["slope"]["down_in"] == pytest.approx(4.1, abs=.2) and one["slope"]["over_ft"] == pytest.approx(11.5, abs=.4)
    assert one["slope"]["lower_end"][0] < 11 and one["slope"]["higher_end"][0] > 21
    zero = one["z"]
    assert all(z - zero == pytest.approx(.03 * (x - 16), abs=.02) for x, _, z in one["slope"]["heights"])
    at = {f["name"]: f["at"] for f in doc["faces"]}
    left, right = sorted((o for o in doc["openings"] if o["sill"]), key=lambda o: at[o["face"]])
    assert left["floor"] - zero == pytest.approx(-.15, abs=.02) and right["floor"] - zero == pytest.approx(.15, abs=.02)
    assert left["sill"] - right["sill"] == pytest.approx(.3, abs=.03) and left["head"] - right["head"] == pytest.approx(.3, abs=.03)


def test_a_level_floor_has_nothing_new(seen_level):
    doc = surveyed(0)
    assert [set(f) for f in doc["floors"]] == [{"z", "square_feet", "x", "y"}] and len(doc["openings"]) == 2 and all("floor" not in o for o in doc["openings"])


@pytest.mark.parametrize("tilt, maps, says", [(.03, .1, "the phone's height slid"), (.03, None, "NOT KNOWN"), (.018, 1., "no more than a scan's own error")])
def test_a_floor_that_only_seems_to_fall_is_taken_as_level(seen_level, capsys, tilt, maps, says):
    seen_level[0] = maps
    doc = surveyed(tilt)
    said = capsys.readouterr().out
    assert says in said and "taken as level" in said and all("slope" not in f for f in doc["floors"]) and all("floor" not in o for o in doc["openings"])


def test_a_door_down_to_a_floor_that_falls_keeps_its_sill():
    """the floor before it is at .2 ft; and one 9 ft off is none of its own"""
    falls = [Some(under=lambda at: (np.array([.2]) / FT, np.array([far])))]
    for far, wants in ((0., dict(sill=0, head=6.8, floor=.2)), (9 / FT, dict(sill=0, head=7.))):
        o = dict(sill=0, head=7.)
        walls.over_the_floor(o, np.zeros(2), falls)
        assert o == wants


@pytest.mark.parametrize("name, along, at", [("x1", [2., 4], [6, 3]), ("y1", [2., 4], [3, 8]), ("s1", [1., 3], [2, 1])])
def test_the_place_before_an_opening(name, along, at):
    rows = [dict(name="x1", looks="+x", at=5.), dict(name="y1", looks="-y", at=9.)]
    slanted = [dict(name="s1", line=[[0, 0], [4, 0]], length=4., looks_deg=90.)]
    assert walls.spot(dict(face=name, along=along), rows, slanted) == pytest.approx(at)


def test_how_a_fall_is_said():
    assert "THIS FLOOR IS NOT LEVEL: 5.3 in over 29 ft, after 0.3% that the whole scan leans, lower at x 3.4, y 5.0" in walls.fallen(dict(down_in=5.3, over_ft=29.2, scan_leans_percent=-.28, lower_end=[3.4, 5.], higher_end=[30., 5.])) and walls.fallen(None) == ""
