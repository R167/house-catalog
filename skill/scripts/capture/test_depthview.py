"""depthview.py: which points stay, where the floor, the stairs and the rooms are, and what is said to be covered."""
import re
from types import SimpleNamespace as Some

import numpy as np
import pytest
from PIL import Image

import depthview as D
import fusion
import walls
from checked import Broken
from roomcapture import Camera

UP, DOWN = (0, 0, 1), (0, 0, -1)


def camera(w, h, f, eye=(0, 0, 0)):
    """looks along -z, y up"""
    T = np.eye(4)
    T[:3, 3] = eye
    return Camera([[f, 0, (w - 1) / 2], [0, f, (h - 1) / 2], [0, 0, 1]], T, w, h)


def spread(*sides):
    """all points of a grid, one array of numbers for each axis"""
    return np.stack(np.meshgrid(*sides, indexing="ij"), -1).reshape(-1, 3).astype(float)


def cloud(*pieces, **more):
    """A cloud in the axes of the plan, out of (points, the way they look, kind)"""
    q, m, kind = ([p[i] for p in pieces] for i in range(3))
    many = [len(p) for p in q]
    return Some(q=np.concatenate(q), m=np.repeat(np.array(m, float), many, 0), kind=np.repeat(np.array(kind, "u1"), many), **more)


# ---- the points

def flat(angle, d=2., w=17, h=48, f=400):
    """depth of a surface that is turned by `angle` from square to the camera"""
    a = np.radians(angle)
    x = (np.arange(w) - (w - 1) / 2) / f
    return np.broadcast_to(d * np.cos(a) / (np.cos(a) - x * np.sin(a)), (h, w)), camera(w, h, f).K


def test_look_gives_place_and_direction():
    z, K = flat(0)
    p, n, conf, _ = D.look(z, np.full(z.shape, 2, "u1"), K)
    assert len(p) > 400
    assert np.allclose(p[:, 2], -2) and np.allclose(n, [0, 0, 1])
    assert (conf == 2).all()


@pytest.mark.parametrize("angle, conf, stays", [(75, 2, True), (79.2, 2, False), (79.2, 1, True), (83, 1, False)])
def test_look_leaves_out_what_is_seen_too_flat(angle, conf, stays):
    z, K = flat(angle)
    p, *_ = D.look(z, np.full(z.shape, conf, "u1"), K)
    assert (abs(p[:, 0]) < .001).any() == stays


def test_look_leaves_out_a_pixel_that_hangs_in_the_air():
    z, K = flat(0)
    z = z.copy()
    z[24, 8] = 2.3
    p, *_ = D.look(z, np.full(z.shape, 2, "u1"), K)
    assert len(p) > 300 and np.allclose(p[:, 2], -2)


def test_look_leaves_out_the_edge_of_a_thing_and_what_is_too_far():
    z, K = flat(0)
    z = z.copy()
    z[:, 9:] = 3
    p, *_ = D.look(z, np.full(z.shape, 2, "u1"), K)
    pixel = np.rint(p[:, 0] / -p[:, 2] * 400 + 8).astype(int)
    assert {5, 12} <= set(pixel) and not {8, 9} & set(pixel)
    assert not len(D.look(z + 4, np.full(z.shape, 2, "u1"), K)[0])


def made_of(monkeypatch, *maps, stream=True, mesh=None):
    """The cloud of a few maps of 64 x 48 from one place: (depth, confidence)"""
    cam = camera(64, 48, 60)
    read = [(float(i), cam, np.array(np.broadcast_to(z, (48, 64)), float), np.array(np.broadcast_to(c, (48, 64)), "u1"), {}) for i, (z, c) in enumerate(maps)]
    monkeypatch.setattr(D, "maps_of", lambda s, world: (iter(read), stream or None))
    return D.Cloud(Some(mesh=lambda: mesh or {}), "w", say=lambda *_: None)


@pytest.mark.parametrize("maps, stays", [([(2, 1)], True), ([(2, 0)], False), ([(2, 0), (2, 0)], True)])
def test_unsure_depth_stays_where_it_came_back(monkeypatch, maps, stays):
    """a sure strip beside it, so that there is a cloud at all"""
    conf = np.full((48, 64), 2)
    conf[:, 32:] = maps[0][1]
    c = made_of(monkeypatch, *[(z, conf) for z, _ in maps])
    unsure = c.p[c.kind == D.UNSURE]
    assert (len(unsure) > 100) == stays
    assert np.allclose(c.p[:, 2], -2)


def test_unsure_depth_says_nothing_where_sure_depth_shows_the_same(monkeypatch):
    c = made_of(monkeypatch, (2, 2), (2.01, 1))
    assert len(c.p) > 300 and (c.kind == D.SURE).all()


def test_what_sure_depth_looks_through_goes(monkeypatch):
    z, conf = np.full((48, 64), 3.), np.full((48, 64), 2)
    z[16:32, 24:40], conf[16:32, 24:40] = 1.6, 1
    seen = made_of(monkeypatch, (z, conf))
    assert (seen.p[:, 2] > -1.7).sum() > 50
    c = made_of(monkeypatch, (z, conf), (3, 2), (3, 2))
    assert len(c.p) > 300 and not (c.p[:, 2] > -1.7).any()


def test_a_sheet_of_the_phones_mesh_fills_in_where_no_depth_is(monkeypatch):
    v = np.array([[.5, 0, -2], [2, 0, -2], [.5, .6, -2]], float)
    mesh = {"w": (v, np.array([[0, 1, 2]]), None)}
    c = made_of(monkeypatch, (2, 2), stream=False, mesh=mesh)
    extra = c.p[c.kind == D.MESH]
    assert len(extra) and extra[:, 0].min() > .9                           # the depth map ends at x = 1.05
    assert not (made_of(monkeypatch, (2, 2), mesh=mesh).kind == D.MESH).any()


def test_a_shiny_floor_hides_what_it_shows_and_not_the_ceiling():
    floor, under, over = spread(np.arange(-1, 1, .02), [.01], np.arange(-1, 1, .02)), spread(np.arange(.1, .4, .02), [-.5], [.1, .2]), spread(np.arange(.1, .4, .02), [2.4], [.1, .2])
    c = object.__new__(D.Cloud)
    c.p, c.kind = np.concatenate([floor, under, over]), np.repeat([D.SURE, D.UNSURE, D.UNSURE], [len(floor), len(under), len(over)])
    c.eyes = np.array([[0, 1.4, 0]])
    places = np.unique(fusion.keys(c.p[c.kind == D.UNSURE], D.JUDGE))
    c.from_ = np.zeros((len(places), 3), int), places
    gone = c.ghosts()
    assert gone[len(floor):-len(over)].all()
    assert not gone[:len(floor)].any() and not gone[-len(over):].any()


def test_strewn_points_lie_on_the_triangle():
    p, n = D.strewn(np.array([[0, 1, 0], [1.2, 1, 0], [0, 1, 1.2]]), np.array([[0, 1, 2]]), .01)
    assert len(p) == 72
    assert np.allclose(p[:, 1], 1) and (p[:, 0] + p[:, 2] <= 1.2 + 1e-9).all() and np.allclose(abs(n[:, 1]), 1)


def test_a_mesh_with_more_surface_than_a_house_is_refused():
    v = np.array([[0, 0, 0], [1.3, 0, 0], [0, 0, 1.3]])
    with pytest.raises(Broken, match="more surface than a house"):
        D.strewn(v, np.zeros((10_000, 3), int) + [0, 1, 2], D.CELL ** 2 / 1.5)


@pytest.mark.parametrize("names, seconds", [({"depth.bin"}, [0, .3, .6, .9]), (set(), [5])])
def test_maps_are_read_evenly_or_come_from_the_photos(monkeypatch, names, seconds):
    z = np.full((4, 4), 2.), np.full((4, 4), 2)
    rows = [dict(t=i / 10, depth=1, world="w", tracking="normal") for i in range(10)] + [dict(t=.95, depth=1, world="other", tracking="normal"), dict(t=2, depth=1, world="w", tracking="limited")]
    monkeypatch.setattr(fusion, "Stream", lambda s: Some(rows=rows, depth=lambda r: z, camera=lambda r, w, h: None))
    fix = np.eye(4)
    fix[0, 3] = .5                                                          # what the phone corrected later
    photo = Some(t=5, fix=fix, depth=lambda: z, row={"depth": {"K": np.eye(3), "T": np.eye(4)}})
    read, stream = D.maps_of(Some(names=names, usable=lambda world: [photo, Some(row={})]), "w")
    read = list(read)
    assert [t for t, *_ in read] == seconds and bool(stream) == bool(names) and (names or read[0][1].origin.tolist() == [.5, 0, 0])


# ---- floors, stairs, rooms

def test_the_floor_under_the_camera_goes_up_the_steps():
    """Four steps of .2 m, 1 m deep, and under them what a shiny floor shows"""
    steps = [(spread(np.arange(i, i + 1, .05), np.arange(-.5, .5, .05), [.2 * i]), UP, D.SURE) for i in range(4)]
    at = np.array([[i + .5, 0, .2 * i + 1.4 + .1 * (i % 2)] for i in range(4)])
    c = cloud(*steps, (steps[0][0] - [0, 0, .3], UP, D.UNSURE), at=np.repeat(at, 9, 0), t=np.arange(36.))
    assert np.allclose(D.floor_along(c)[4::9], [0, .2, .4, .6])


def test_the_lowest_height_that_many_points_share():
    """30 at 0 and 40 at .5; three strays under them, and 5 points alone are none"""
    z = np.r_[np.zeros(30), np.full(40, .5), [-1, -.9, -.8]]
    assert D.near_best(z, .04, 12) == 0 and D.near_best(z[:5], .04, 12) is None


def test_a_hole_that_one_map_saw_does_not_move_the_floor():
    """30 cm deep and 1 m long, under the sixth of eleven maps"""
    x = np.arange(0, 11, .05)
    flat = spread(x, np.arange(-.4, .4, .05), [0])
    flat[abs(flat[:, 0] - 5.5) < .5, 2] = -.3
    c = cloud((flat, UP, D.SURE), at=np.array([[i + .5, 0, 1.4] for i in range(11)]), t=np.arange(11.))
    assert np.allclose(D.floor_along(c), 0)


def climb(rise, seconds=9, before=20, after=20):
    """the floor under a camera, by the third of a second: level, up, level"""
    f = np.r_[np.zeros(before), np.linspace(0, rise, seconds * 3), np.full(after, rise)]
    return Some(floor=f, t=np.arange(len(f)) / 3, stream=True, at=np.c_[np.arange(len(f)) * .2, np.zeros(len(f)), f + 1.4])


def test_a_flight_is_where_the_floor_rises():
    (a, b), = D.flights(climb(1.8))
    assert 14 <= a <= 21 and 45 <= b <= 52


def test_a_step_and_a_level_walk_are_no_flight():
    assert not D.flights(climb(.4, seconds=2)) and not D.flights(climb(0))


def test_two_storeys_and_the_stair_between_them():
    c = climb(1.8)
    down, up, stair = D.storeys(c, [])
    assert down[1] is None and up[1] is None and len(stair[1]) == 1
    assert max(down[0]) < min(stair[0]) <= max(stair[0]) < min(up[0])
    assert len(down[0]) + len(up[0]) + len(stair[0]) == len(c.t)


def test_who_sat_over_a_bed_was_over_the_floor():
    c = climb(0)
    c.floor[:] = .45
    D.storeys(c, [(0., 12.)])
    assert (c.floor == 0).all()


def test_depth_draws_in_the_frame_of_the_walls(monkeypatch):
    frame = walls.Frame(.3, -1.4)
    frame.low = np.array([1., 2, 0])
    p = spread([0, 1, 2], [-1.4], np.arange(0, 2, .1))
    c = Some(p=p, n=np.tile([0., 1, 0], (len(p), 1)), kind=np.zeros(len(p), "u1"), eyes=np.array([[1., 0, 1]]), t=np.zeros(1), s=None, world="w")
    monkeypatch.setattr(walls, "own", lambda s, world, say: (frame, None, [(0., 9.)]))
    assert D.frame_of(c) == [(0., 9.)] and c.frame is frame and c.same
    assert np.allclose(c.q, frame.points(p)) and np.allclose(c.at, frame.points(c.eyes))


def test_without_a_floor_for_the_walls_depth_has_a_frame_of_its_own(monkeypatch):
    def none(*_, **__):
        raise SystemExit("no floor was seen")
    p = spread([0, 1, 2], [-1.4], np.arange(0, 2, .1))
    c = Some(p=p, n=np.tile([0., 1, 0], (len(p), 1)), kind=np.zeros(len(p), "u1"), eyes=np.array([[1., 0, 1]]), t=np.zeros(1), s=None, world="w")
    monkeypatch.setattr(walls, "own", none)
    monkeypatch.setattr(walls, "heading", lambda p, n: 0.)
    assert D.frame_of(c) == [] and not c.same
    assert np.allclose(c.q.min(0), 0)


def test_plan_to_world_is_the_way_back():
    frame = walls.Frame(.7, -1.42)
    frame.low = np.array([3., -2, 0])
    q = np.array([[1., 2, 3], [-4, 5, .5]])
    T = D.plan_to_world(frame)
    assert np.allclose(np.c_[frame.points(q) * walls.FT, np.ones(2)] @ T.T[:, :3], q)
    assert np.isclose((T @ [7, 3, 0, 1])[1], -1.42)                         # z 0 is the floor


def group(at, *pieces, **more):
    at = np.array(at, float)
    c = cloud(*pieces, at=at, t=np.arange(len(at)) * 1., floor=np.zeros(len(at)), stream=None, **more)
    g = D.Group(c, np.arange(len(at)), None)
    c.groups = [g]
    return g


def within(g, x0, x1, y0, y1):
    x, y = (g.low[i] + (np.arange(g.n[i]) + .5) * D.PLAN for i in (0, 1))
    return ((x > x0) & (x < x1))[:, None] & ((y > y0) & (y < y1))[None]


@pytest.mark.parametrize("stood, parts", [([1.5, 4.7], 2), ([1.5], 1)])
def test_a_doorway_parts_two_rooms_and_only_those_that_somebody_stood_in(stood, parts):
    """Two rooms of 3 x 3 m, with a doorway of .8 m in the wall between them"""
    g = group([(x, 1.5, 1.4) for x in stood], (np.array([[0, 0, 0], [6.2, 3, 2.5]]), UP, 0))
    free = within(g, 0, 3, 0, 3) | within(g, 3.2, 6.2, 0, 3) | within(g, 2.9, 3.3, 1.1, 1.9)
    g.part_up(free)
    assert len(g.parts) == parts
    assert all(8.7 < p.square < 10 for p in g.parts)                       # a little of what is seen through the doorway may go with a room
    assert not (g.parts[0].area & g.parts[-1].area).any() or parts == 1


@pytest.mark.parametrize("post", [True, False])
def test_free_is_what_a_map_looks_through_and_nothing_stands_in(post):
    """One map from 1.4 m up that sees a wall 2 m ahead, which is +y on the plan, and perhaps a post 1 m ahead that this map does not show"""
    things = [(spread([.31], [1.], np.arange(.9, 1.9, .02)), (0, -1, 0), 0)] * post
    m = fusion.Map(0, camera(256, 192, 160, (0, 1.4, 0)), np.full((192, 256), 2.), np.full((192, 256), 2), None)
    g = group([(0, 0, 1.4)], (spread([-1, 1], [0., 2.], [0, 2.5]), (0, -1, 0), 0), *things, maps=[m], frame=walls.Frame(0, 0))
    free = g.find_free()
    at = lambda x, y: free[tuple(((np.array([x, y]) - g.low) / D.PLAN).astype(int))]
    assert at(-.29, 1.) and at(.31, 1.) != post
    assert not at(-.6, 2.3)


def test_what_belongs_to_the_storey_above_is_not_over_this_floor():
    """The floor above is at 2.7 m, over all of this one: a lamp at 2.4 m hangs over this floor, and a chair at 3.5 m stands on the other"""
    g = group([(1, 1, 1.4)], (np.array([[1, 1, 2.4], [1, 1, 3.5], [0, 0, 0], [2, 2, 0]]), UP, 0))
    assert g.over()[:2].tolist() == [2.4, 3.5]
    g._over = None
    g.c.groups = [g, Some(parts=[Some(near=np.ones(g.n, bool))], low=g.low, floor=np.full(g.n, 2.7))]
    assert g.over()[:2].tolist() == [2.4, np.inf]


# ---- what is covered

def room(ceiling=D.UNSURE, window=D.UNSURE):
    """2 x 2 m and 2.5 m high. Its ceiling, and a window of .8 x 1 m in the wall y = 0, are of another kind than the rest"""
    flat, high = np.arange(.02, 2, .04), np.arange(.02, 2.5, .04)
    front = spread(flat, [0], high)
    glass = (abs(front[:, 0] - 1) < .4) & (abs(front[:, 2] - 1.4) < .5)
    pieces = [(spread(flat, flat, [0]), UP, 0), (spread(flat, flat, [2.5]), DOWN, ceiling), (front[~glass], (0, 1, 0), 0), (front[glass], (0, 1, 0), window),
              (spread(flat, [2], high), (0, -1, 0), 0), (spread([0], flat, high), (1, 0, 0), 0), (spread([2], flat, high), (-1, 0, 0), 0)]
    g = group([(.5, .5, 1.4), (1.5, 1.5, 1.4)], *[p for p in pieces if p[2] is not None])
    area = within(g, 0, 2, 0, 2)
    p, g.free = D.Part(g, area, D.wide(area, 5)), area
    p.number = g.number = 1
    g.parts = [p]
    return g, p


@pytest.mark.parametrize("kind, name", [(D.SURE, "sure"), (D.UNSURE, "unsure"), (D.MESH, "mesh")])
def test_cover_tells_the_kinds_of_depth_apart(kind, name):
    g, p = room(ceiling=kind)
    D.cover(g)
    assert p.cover["ceiling"][name] > .95 and p.cover["floor"]["sure"] > .95
    assert abs(p.height - 2.5) < .01 and abs(p.square - 4) < .4


def test_a_window_is_the_one_hole_that_only_unsure_depth_covers():
    g, p = room(ceiling=D.SURE)
    D.cover(g)
    assert p.cover["walls"]["sure"] > .75
    hole, = p.holes
    assert (hole["in"], hole["covered_by"], hole["side"]) == ("walls", "only unsure depth", "bottom")
    assert abs(hole["square_m"] - .64 * .8) < .15                          # its edge is sure, from the wall beside it
    assert np.allclose(hole["above_floor"], [.9, 1.9], atol=.15)
    assert np.allclose(hole["middle"], [1, 0], atol=.3)


def test_a_wall_with_no_depth_at_all_has_a_hole():
    g, p = room(ceiling=D.SURE, window=None)
    D.cover(g)
    assert [h["covered_by"] for h in p.holes] == ["nothing"]


def test_one_section_along_and_one_across():
    _, p = room()
    (k, at, lo, hi), (across, *_) = D.cuts_of(p)[:2]
    assert {k, across} == {0, 1}
    assert .2 < at < 1.8 and abs(lo + .5) < .1 and abs(hi - 2.5) < .1


def test_a_stair_is_cut_along_its_flight_first():
    g, p = room()
    g.c.at, g.stairs = np.array([[.3, 1., 1.4], [1., 1, 1.8], [1.7, 1, 2.2]]), [(0, 2)]
    (k, at, lo, hi), (across, *_) = D.cuts_of(p)
    assert (k, across) == (0, 1) and at == 1 and lo < .1 and hi > 1.9


def test_the_words_say_how_high_the_ceiling_is_and_what_covers_it():
    g, p = room()
    D.cover(g)
    p.letters, g.c.groups = ["A", "B"], [g]
    g.c.s, g.c.world, g.c.maps, g.c.share, g.c.same = Some(info=dict(id="made-up", worlds=[dict(id="w"), dict(id="w-2")])), "w", [0], [.1, .2, .7], True
    said = D.words_of(g.c)
    assert "ceiling mostly 8.20 (8'2\")" in said and "sections A, B" in said
    line, = (l for l in said.splitlines() if l.startswith("  ceiling"))
    assert "only unsure 100%" in line
    assert "Not in here: world w-2" in said


# ---- what is told, in feet

def test_what_depth_json_holds_is_in_feet():
    """10 ft are 3.048 m, and 100 sq ft are 9.290304 m2; what is no length stays"""
    told = dict(floor=3.048, ceiling_over_floor=2.4384, walked=[3.048], free_ground_square_m=9.290304, cover=dict(floor=dict(square_m=9.290304, sure=.5)), part=2, stairs=False,
                holes=[dict(square_m=.9290304, x=[.3048, .6096], y=[0, 3.048], middle=[.3048, 1.524], above_floor=[.6096, .9144], side="top")], sections=[dict(letter="A", along="x", y=.3048, **{"from": -.3048, "to": 3.048})])
    got = D.in_feet(told)
    assert got["floor"] == pytest.approx(10) and got["ceiling_over_floor"] == pytest.approx(8) and got["free_ground_square_ft"] == pytest.approx(100) and (got["part"], got["stairs"], got["walked"]) == (2, False, [3.048])
    assert got["cover"] == dict(floor=dict(square_ft=pytest.approx(100), sure=.5))
    hole, = got["holes"]
    assert hole == dict(square_ft=pytest.approx(10), x=pytest.approx([1, 2]), y=pytest.approx([0, 10]), middle=pytest.approx([1, 5]), above_floor=pytest.approx([2, 3]), side="top")
    assert got["sections"] == [dict(letter="A", along="x", y=pytest.approx(1), **{"from": pytest.approx(-1), "to": pytest.approx(10)})]


def test_feet_and_inches():
    assert [D.feet(m) for m in (2.5, .3048, 0, -.0508, .6)] == ["8'2\"", "1'0\"", "0'0\"", "-0'2\"", "2'0\""]


# ---- pictures

def test_a_place_said_to_be_huge_is_drawn_no_larger_than_the_page():
    drawn = []

    def draw(ppm, text):
        drawn.append(ppm)
        return Image.new("RGB", (int(400 * ppm), int(300 * ppm)))
    c = Some(s=Some(info=dict(id="made-up")), kind=np.zeros(1))
    D.overview(c, [Some(size=np.array([400., 300.]), draw=draw)] * 3, [], [], "")
    assert drawn and max(drawn) * 400 <= 2000


def test_a_world_that_is_not_there_is_refused():
    with pytest.raises(SystemExit, match="no world 'w-x'"):
        D.run(Some(info=dict(worlds=[dict(id="w-a")])), "never-made", "w-x")


# ---- the drawings: where a thing lies on them, and the feet that are written there

@pytest.fixture
def written(monkeypatch):
    """What is written on a picture: (words, x, y)"""
    said, real = [], D.say_at

    def say_at(d, xy, words, *more, **kw):
        said.append((words, *xy))
        real(d, xy, words, *more, **kw)
    monkeypatch.setattr(D, "say_at", say_at)
    return said


def furnished():
    """The room of 2 x 2 x 2.5 m with a post at x 1.5, y 1.8, from the floor up to 1.5 m"""
    g, p = room(ceiling=D.SURE, window=D.SURE)
    post = spread(np.arange(1.44, 1.56, .02), np.arange(1.74, 1.86, .02), np.arange(.02, 1.5, .02))
    c = g.c
    c.q, c.m, c.kind = np.r_[c.q, post], np.r_[c.m, np.tile([1., 0, 0], (len(post), 1))], np.r_[c.kind, np.zeros(len(post), "u1")]
    g._over = None
    D.cover(g)
    p.cuts, p.letters, p.holes = [], [], []
    return g, p


def dark(im, x, y):
    """Something is drawn at the pixel or beside it"""
    return np.asarray(im)[y - 2:y + 3, x - 2:x + 3].min() < 160


@pytest.mark.parametrize("cut, way, x, name", [((0, 1.8, 0., 2.), 1, 150, "A, to the top"), ((0, 1.8, 0., 2.), -1, 49, "A, to the bottom"), ((1, 1.5, 0., 2.), 1, 19, "A, to the right"), ((1, 1.5, 0., 2.), -1, 180, "A, to the left")])
def test_a_section_is_seen_from_its_own_side(cut, way, x, name):
    """100 pixels a metre. Who looks up the plan has x growing to the right, who looks to the right has y growing to the left"""
    _, p = furnished()
    v = D.Section(p, cut, way, "A")
    top, _ = D.margins(15)
    im, high = v.draw(100), top + 255 - 100                                 # 1 m over the floor, which lies 5 cm over the lower edge
    assert v.name == name and dark(im, x + 1, high) and not dark(im, 200 - x + 1, high)


def test_a_section_says_how_high_the_ceiling_is_in_feet(written):
    _, p = furnished()
    D.Section(p, (0, 1., 0., 2.), 1, "A").draw(200)
    assert {w for w, *_ in written} >= {"A, to the top", "8.2", "5 ft"}


def test_the_plan_from_above_has_y_up_the_page():
    g, _ = furnished()
    v = D.Plan(g, "above")
    im, (top, _) = v.draw(100), D.margins(15)
    h = int(v.size[1] * 100)
    at = lambda x, y: (1 + round((x - v.lo[0]) * 100), top + h - round((y - v.lo[1]) * 100))
    assert dark(im, *at(1.5, 1.8)) and not dark(im, *at(1.5, .2)) and not dark(im, *at(.5, 1.8))
    assert v.name == "floor 1: from above, knee to head height"


def test_the_plan_of_the_ceiling_says_its_height_in_feet(written):
    g, p = furnished()
    v = D.Plan(g, "ceiling")
    v.draw(50)
    assert [w for w, *_ in written].count("8.2") >= 1 and v.scale == pytest.approx((2.5, 2.8)) and "8'2\"" in [w for w, *_ in written]


def test_the_rulers_are_in_feet(written):
    """A picture of 10 x 6 ft at 100 pixels a metre: 5 ft are 152.4 pixels. y grows up the page, which is 182 high under a title of 25"""
    v = object.__new__(D.Plan)
    v.lo, v.hi, v.what, v.name = np.zeros(2), np.array([3.05, 1.83]), "above", "made up"
    im = D.framed(Image.new("RGB", (304, 182), "white"), v, 100, 15)
    along, up = ([(w, *q) for w, *q in written if w.isdigit() and (q[1] == 26) == flat] for flat in (True, False))
    assert [(w, round(x)) for w, x, _ in along] == [("0", 3), ("5", 155), ("10", 308)]
    assert [(w, round(y)) for w, _, y in up] == [("0", 207), ("5", 55)]
    line = np.flatnonzero((np.asarray(im)[25 + 182 + 9, :157] < 50).all(1))
    assert line.max() - line.min() == pytest.approx(152, abs=2) and "5 ft" in [w for w, *_ in written]


def test_a_cut_is_marked_on_the_plan(written):
    g, p = furnished()
    p.cuts, p.letters = [(0, 1., 0., 2.), (1, .5, 0., 2.)], ["A", "B"]
    v = D.Plan(g, "above")
    v.draw(100)
    h = int(v.size[1] * 100)
    put = {w: (x, y) for w, x, y in written}
    assert put["A"] == pytest.approx(((0 - v.lo[0]) * 100, h - (1 - v.lo[1]) * 100), abs=8) and put["B"] == pytest.approx(((.5 - v.lo[0]) * 100, h - (0 - v.lo[1]) * 100), abs=10)


def test_the_words_have_the_room_and_its_hole_in_feet():
    """2 x 2 m are 6.6 x 6.6 ft; the window is from .9 to 1.9 m, which is 3.0 to 6.2 ft"""
    g, p = room(ceiling=D.SURE)
    D.cover(g)
    p.letters, g.c.groups = ["A"], [g]
    g.c.s, g.c.world, g.c.maps, g.c.share, g.c.same = Some(info=dict(id="made-up", worlds=[dict(id="w")])), "w", [0], [.1, .2, .7], True
    p.holes[0]["number"] = 3
    said = D.words_of(g.c)
    number = lambda words: [float(n) for n in re.findall(r"-?\d+\.\d+|-?\d+", words)]
    part, = (l for l in said.splitlines() if l.startswith("part 1"))
    _, x0, x1, y0, y1, area, floor, height, *_ = number(part)
    assert [x0, x1, y0, y1] == pytest.approx([0, 6.6, 0, 6.6], abs=.4) and area == pytest.approx(43, abs=5) and floor == 0 and height == 8.2 and "walked at 0:00-0:01" in part
    hole, = (l for l in said.splitlines() if "hole 3" in l)
    assert "(bottom side)" in hole and number(hole)[-2:] == pytest.approx([3., 6.2], abs=.5) and number(hole)[2:4] == pytest.approx([2., 4.6], abs=.6)


@pytest.mark.parametrize("gone, side", [((2, 0), "right"), ((0, 0), "left"), ((2, 1), "top"), ((0, 1), "bottom")])
def test_a_wall_that_is_missing_is_named_by_its_side(gone, side):
    at, axis = gone
    g, p = room(ceiling=D.SURE, window=D.SURE)
    c = g.c
    stays = ~((abs(c.q[:, axis] - at) < .001) & (abs(c.m[:, axis]) > .5))
    c.q, c.m, c.kind = c.q[stays], c.m[stays], c.kind[stays]
    D.cover(g)
    assert max(p.holes, key=lambda h: h["square_m"])["side"] == side


def test_seconds_and_letters():
    assert [D.clock(t) for t in (0, 65.9, 600)] == ["0:00", "1:05", "10:00"] and [D.letter(i) for i in (0, 25, 26, 53)] == ["A", "Z", "AA", "BB"]


@pytest.mark.parametrize("up, corner", [((0, 1), (0, 0)), ((-1, 0), (0, 2)), ((0, -1), (3, 2)), ((1, 0), (3, 0))])
def test_a_picture_is_turned_upright(up, corner):
    """`up` is which way of the camera (right, up) is up in the world, `corner` the pixel (x, y) of a picture of 4 x 3 that comes to the upper left"""
    im = Image.new("L", (4, 3))
    im.putpixel(corner, 255)
    T = np.eye(4)
    T[1, :2] = up
    assert D.upright(im, T).getpixel((0, 0)) == 255


def test_the_raw_maps_say_their_feet_and_their_share():
    """from 1 to 4 m, a quarter of it unsure"""
    z, conf = np.repeat(np.linspace(1, 4, 101)[:, None], 100, 1), np.full((101, 100), 2)
    conf[:, :25] = 1
    row = Some(depth=lambda: (z, conf), photo=lambda box: None)
    c = Some(stream=None, maps=[Some(mm=z * 1000, T=np.eye(4))], rows=[row], t=[65.], groups=[Some(parts=[Some(number=2, maps=np.array([0]))])])
    (photo, deep, words, more), = D.raw_sheet(c, 20)
    assert photo is None and deep.size == (100, 101) and words == "1:05, part 2" and more == "3 to 13 ft, 25% unsure"
