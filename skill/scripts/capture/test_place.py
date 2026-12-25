"""place.py: a walk's place in the house, and the catalog's words for it. The pixel and the cameras along a drift are also in shots.test.ts of the catalog's web page, so that both mean the same."""
import json

import numpy as np
import pytest

import fusion
import made
import place as places
from place import FT, Place
from roomcapture import Camera

MOVES = np.array([[0, 0, 0, 0, 0], [3, .5, -.2, .1, .02], [6, .9, -.4, .1, .03]])


def test_feet_by_hand():
    """not turned: x stays, the phone's -z is up the plan, its y is the height"""
    p = Place(0, [10, 20, 1])
    assert np.allclose(p.points([1, 2, -3]), [10 + FT, 20 + 3 * FT, 1 + 2 * FT]) and np.allclose(p.ways([0, .6, -.8]), [0, .8, .6])
    assert np.allclose(Place(np.pi / 2, [0, 0, 0]).points([1, 0, 0]), [0, FT, 0])                    # turned to the left


def test_there_and_back():
    p, q = Place(.7, [10, -5, 2]), [[1., 2, 3], [-4, 0, .5]]
    assert np.allclose(p.back(p.points(q)), q) and np.allclose(p.back_ways(p.ways(q)), q)


@pytest.fixture
def file(tmp_path):
    """Writes a record of the catalog; a place comes from a file"""
    def write(v, name="record.json"):
        (tmp_path / name).write_text(v if isinstance(v, str) else json.dumps(v))
        return str(tmp_path / name)
    return write


def test_the_catalog_says_the_same(file):
    p = Place(.7, [10, -5, 2], drift=MOVES)
    got = places.load(file({"entities": [{"code": "none", "attrs": {"session": "x", **p.fields()}}]}))
    assert np.allclose(got.points([3, 1, -4]), p.points([3, 1, -4]), atol=2e-3)
    back = np.stack([np.interp(MOVES[:, 0], got.drift[:, 0], got.drift[:, i]) for i in range(1, 5)], 1)
    assert (abs(back - MOVES[:, 1:]) < [.03, .03, .03, np.radians(.2)]).all()


def test_what_the_catalog_gets_in_numbers():
    """turned by .7 and .02 rad to the left, which is 40.107 and 1.1 degrees the other way on a compass"""
    got = Place(.7, [10.1234, -5.4567, 2.0004], drift=MOVES[:2]).fields()
    assert got == dict(frame_x=10.123, frame_y=-5.457, frame_z=2, frame_rotation=319.893, frame_moves=[dict(second=0, x=0, y=0, z=0, turn=0), dict(second=3, x=.5, y=-.2, z=.1, turn=-1.1)])
    assert Place(0, [0, 0, 0]).fields()["frame_rotation"] == 0


def test_a_quarter_turn_by_hand(file):
    """the walk of made.py, whose ahead is -x of the house"""
    p = places.load(file(made.RECORD))
    assert np.allclose(p.points([[0, 0, 0], [.3048, .6096, -.9144]]), [[20, 35, 5], [17, 36, 7]]) and np.allclose(p.ways([[1, 0, 0], [0, 0, -1]]), [[0, 1, 0], [-1, 0, 0]])
    assert np.allclose(made.at([17, 36, 7]), [.3048, .6096, -.9144])       # and so does the room of made.py


def test_a_point_is_at_the_pixel_where_the_3d_view_has_it(file):
    down, side = np.radians(20), np.radians(35)
    T = np.eye(4)
    T[:3, :3] = np.array([[np.cos(side), 0, np.sin(side)], [0, 1, 0], [-np.sin(side), 0, np.cos(side)]]) @ np.array([[1, 0, 0], [0, np.cos(down), np.sin(down)], [0, -np.sin(down), np.cos(down)]])
    T[:3, 3] = 1, 1.5, -2
    place = places.load(file(dict(frame_x=10, frame_y=20, frame_z=4, frame_rotation=30)))
    x, y, _ = Camera([[300, 0, 209.5], [0, 300, 139.5], [0, 0, 1]], T, 400, 300).project(place.back([12, 32, 5]))
    assert (x, y) == pytest.approx((97.335, 167.452), abs=.001)


@pytest.mark.parametrize("t, at, ahead", [(0, (1, 2, .5), (1, 0, 0)), (15, (2, 1, .25), (.5 ** .5, .5 ** .5, 0)), (99, (3, 0, 0), (0, 1, 0))])
def test_a_camera_along_a_drift_is_where_the_3d_view_has_it(file, t, at, ahead):
    p, T = places.load(file(dict(frame_x=10, frame_y=20, frame_z=4, frame_rotation=0, frame_moves=[dict(second=10, x=1, y=2, z=.5, turn=90), dict(second=20, x=3)]))), np.eye(4)
    T[:3, 3] = 1, 1.5, -2
    B = p.bent(T, t) @ T
    assert np.allclose(p.points(B[:3, 3]), np.add((10 + FT, 20 + 2 * FT, 4 + 1.5 * FT), at)) and np.allclose(p.ways(-B[:3, 2]), ahead)


def test_a_drift_in_few_rows_says_the_same():
    t = np.arange(0, 100, 1.)
    rows = np.c_[t, np.interp(t, [0, 40, 99], [0, 2, 2]) + .006 * np.sin(t), np.zeros((100, 3))]
    few = places.thinned(rows)
    assert len(few) < 8 and abs(np.interp(t, few[:, 0], few[:, 1]) - rows[:, 1]).max() < .021
    wild = np.c_[np.arange(400.), np.random.default_rng(1).normal(0, 1, (400, 4))]
    assert len(places.thinned(wild)) <= 50


def test_a_turn_of_a_degree_counts_when_rows_are_left_out():
    """second, x, y, z, and degrees: 1 is ten times what may be left out, and .08 is less than that"""
    rows = lambda turn: np.array([[0., 0, 0, 0, 0], [5, 0, 0, 0, turn], [9, 0, 0, 0, 0]])
    assert len(places.thinned(rows(1.))) == 3 and len(places.thinned(rows(.08))) == 2


def test_a_place_that_moves_the_cameras(tmp_path):
    """a walk.npz, as align writes it, for the capture that it is of"""
    mesh = b"ply\nelement vertex 3\nelement face 1\nend_header\n" + np.array([(([-9, -9, -2],), 0), (([9, -9, -2],), 0), (([0, 9, -2],), 0)], [("p", "<f4", (1, 3)), ("w", "u1")]).tobytes() + b"\x03" + np.array([0, 1, 2], "<i4").tobytes() + b"\x01"
    files = {"mesh.ply": mesh, **made.still(t=3.), **made.frames((3., np.eye(4), None))}
    walk, s = tmp_path / "walk.npz", made.capture(files, planes_json=[made.level("a", 0, 0, 0, 3, 3), made.upright("b", (0, 0), (3, 0), [0, 0, 1])])
    places.save(walk, Place(0, [10, 20, 0], world="w-a", drift=MOVES), s, np.array([[.3048, .6096, -.9144]]), np.array([[0, .6, -.8]]), np.array([[1, 2, 3]], "u1"))
    with np.load(walk) as z:
        assert np.allclose(z["P"], [[11, 23, 2]]) and np.allclose(z["N"], [[0, .8, .6]]) and z["C"].tolist() == [[1, 2, 3]] and z["src"].tolist() == [0]
    assert s.mesh_hit("w-a", np.zeros(3), np.array([0, 0, -1.]))
    p = places.load(walk, s)
    assert not s.mesh() and s.mesh_hit("w-a", np.zeros(3), np.array([0, 0, -1.])) is None      # what the phone made on the way cannot follow
    stream = fusion.Stream(s)
    for cam in (s.stills["0001"].cam, stream.camera(stream.rows[0])):
        assert np.allclose(p.points(cam.origin), [10.5, 19.8, .1])
    assert [q.id for q in s.planes("w-a")] == ["a"]                         # the phone's own walls were made on the way
    with pytest.raises(SystemExit, match="put right for its drift already"):
        places.load(walk, s)


def test_a_walk_without_colours_has_none(tmp_path):
    p = np.array([[0, 1, 0]])
    for c in (None, np.array([[1, 2, 3]], "u1")):
        places.save(tmp_path / "walk.npz", Place(0, [10, 20, 0], world="w-a"), made.capture(), p, p, c)
        with np.load(tmp_path / "walk.npz") as z:
            assert ("C" in z) == (c is not None) and z["P"].shape == (1, 3)


@pytest.mark.parametrize("v, why", [("no json", "is no place of a walk"), ({}, "lacks frame_x, frame_y, frame_z, frame_rotation"), (dict(frame_x=1, frame_y=2, frame_z=True, frame_rotation=0), "lacks frame_z"),
                                    (dict(frame_x=1, frame_y=2, frame_z=float("nan"), frame_rotation=0), "no numbers"), (dict(frame_x=1, frame_y=2, frame_z=3, frame_rotation=0, frame_moves=[1]), "no table of seconds"),
                                    (dict(frame_x=1, frame_y=2, frame_z=3, frame_rotation=0, frame_moves=[]), "is no place of a walk"),
                                    (dict(frame_x=1, frame_y=2, frame_z=3, frame_rotation=0, frame_moves=[dict(second=9), dict(second=3)]), "no table of seconds")])      # it runs backwards
def test_a_file_that_is_no_place(file, v, why):
    with pytest.raises(SystemExit, match=why):
        places.load(file(v))


def test_a_place_of_another_capture_or_world(tmp_path):
    walk = tmp_path / "walk.npz"
    for of, world, why in (("another", "w-a", "another capture"), ("made-up", "w-b", "holds for world w-b")):
        np.savez(walk, th=0., t=np.zeros(3), capture=of, world=world)
        with pytest.raises(SystemExit, match=why):
            places.load(walk, made.capture(), "w-a")


def test_a_walk_that_nothing_holds_in_the_house_is_no_record():
    loose, firm = Place(0, [0, 0, 0], "z"), Place(0, [1, 2, 3])
    assert "NOT those of the house" in loose.units() and not places.record(loose, "")
    assert '"frame_x": 1.0' in places.record(firm, "well")[1] and "0007" in places.record(firm, "well", ["0007"])[-1]


def test_a_walk_that_is_laid_elsewhere_keeps_its_drift():
    """the camera ends where it did, seen from the walk. A quarter turn takes x to y"""
    p = Place(.7, [10, -5, 2], world="w-a", drift=MOVES)
    q = p.moved(2.1, [0, 3, 0], "z")
    T = np.eye(4)
    T[:3, 3] = 1, 2, 3
    assert np.allclose(p.bent(T, MOVES[1, 0]), q.bent(T, MOVES[1, 0])) and p.slid() == q.slid() and (q.held, q.world) == ("z", "w-a")
    assert np.allclose(Place(0, [0, 0, 0], drift=np.array([[1., 1, 0, 5, .2]])).moved(np.pi / 2, [0, 0, 0], "z").drift, [[1, 0, 1, 5, .2]])
    assert Place(0, [0, 0, 0]).moved(1, [0, 0, 0], "z").drift is None
