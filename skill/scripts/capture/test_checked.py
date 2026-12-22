"""checked.py: what a capture may say. Each refusal is a call with the bad value."""

import numpy as np
import pytest

import checked
import fusion
import made
import roomcapture as rc
from checked import Broken, NoCamera

EYE = np.eye(4).tolist()
NAN, INF = float("nan"), float("inf")


def moved(v):
    return [*[r[:] for r in EYE[:0]], [1, 0, 0, v], *EYE[1:]]


def photo(**more):
    return made.still(boxes=[])["stills/0001.json"] | more


def in_part(part, **more):
    row = photo()
    return row | {part: row[part] | more}


@pytest.mark.parametrize("name", ["stills/0001.jpg", "depth.bin", "video/000.mov"])
def test_a_name_inside_the_capture(name):
    assert checked.path(name, "x") == name


@pytest.mark.parametrize("name", ["../../secret", "/etc/hosts", "-i", "http://example.com/x", "a/../b", "a..b", ".hidden", "a//b", "a b", "a\n", "", "x" * 201, None, 7])
def test_a_name_outside_is_refused(name):
    with pytest.raises(Broken):
        checked.path(name, "x")


@pytest.mark.parametrize("part", ["photo", "depth"])
def test_the_files_of_a_photo_are_names_inside(part):
    with pytest.raises(Broken):
        checked.read(checked.STILL, in_part(part, file="../../secret"), "x")


def test_a_photo_as_the_app_writes_it():
    assert checked.read(checked.STILL, photo(more="is left out"), "x") == photo()


@pytest.mark.parametrize("id", ["../../out", "/tmp/out", "a b", "", "0001\n", 7, None])
def test_the_number_of_a_photo(id):
    with pytest.raises(Broken):
        checked.read(checked.STILL, photo(id=id), "x")


@pytest.mark.parametrize("id", ['w"\nfeet = 3', "w\n[[distance]]", "w" * 100, None, 5])
def test_the_name_of_a_capture(id):
    info = made.files()["session.json"]
    assert checked.read(checked.SESSION, info, "x")
    with pytest.raises(Broken):
        checked.read(checked.SESSION, info | dict(id=id), "x")


@pytest.mark.parametrize("part, more", [("depth", dict(shape=[40000, 40000])), ("depth", dict(shape=[300000, 300000])), ("depth", dict(shape=[8, 6000])),
                                        ("photo", dict(width=10000, height=10000)), ("photo", dict(width=20000, height=16)), ("photo", dict(width=30000, height=30000))])
def test_a_picture_of_an_impossible_size(part, more):
    with pytest.raises(Broken) as e:
        checked.read(checked.STILL, in_part(part, **more), "x")
    assert not isinstance(e.value, NoCamera)


# The phone writes a camera that is no number now and then: that photo goes, and the walk stays.
@pytest.mark.parametrize("part, more", [
    ("photo", dict(K=[["nan", 0, "nan"], [0, "nan", "nan"], [0, 0, 1]])), ("photo", dict(K=np.zeros((3, 3)).tolist())), ("photo", dict(T=moved(NAN))), ("photo", dict(T=moved(INF))),
    ("photo", dict(T=np.zeros((4, 4)).tolist())), ("photo", dict(T=np.diag([1., 1, -1, 1]).tolist())), ("photo", dict(T_refined=moved(NAN))), ("depth", dict(T=np.zeros((4, 4)).tolist())), ("depth", dict(K=None))])
def test_a_camera_that_is_no_number_leaves_out_its_photo(part, more):
    with pytest.raises(NoCamera):
        checked.read(checked.STILL, in_part(part, **more), "x")


@pytest.mark.parametrize("more", [dict(hit=dict(position=["nan"] * 3)), dict(check=dict(world=["nan"] * 3, arkit_px=[1, 2])), dict(check=dict(world=[1, 2, 3], arkit_px=["nan"] * 2))])
def test_an_aim_that_is_no_number_leaves_out_its_photo(more):
    with pytest.raises(NoCamera):
        checked.read(checked.STILL, photo(**more), "x")


def test_a_photo_outside_is_refused_also_with_a_broken_camera():
    with pytest.raises(Broken) as e:
        checked.read(checked.STILL, in_part("photo", file="../../secret", K=None), "x")
    assert not isinstance(e.value, NoCamera)


def test_a_tap_whose_aim_is_no_number_stays():
    row = dict(t=1, type="press", still="0001")
    assert checked.read(checked.EVENT, row | dict(hit=dict(position=["nan"] * 3)), "x") == row


def test_no_control_signs_in_what_somebody_said():
    got = checked.read(checked.PHRASE, dict(t0=0, t1=1, text="a\x1b[2Jb\u202e\n", words=[dict(t0=0, t1=1, w="\x1b[2Jred\u202e\n")]), "x")
    assert got["text"] == "a [2Jb  " and got["words"][0]["w"].isprintable()


@pytest.mark.parametrize("p", [[[0, 0, 0], [300, 0, 0]], [[0, 0, 0], [NAN, 0, 0]], [[0, 0, 0], [INF, 0, 0]]])
def test_a_cloud_that_is_no_house(p):
    with pytest.raises(Broken):
        checked.place(np.array(p, "f4"))


def test_a_cloud_that_is_one():
    p = np.array([[0, 0, 0], [150, 0, 0]])
    assert checked.place(p) is p and not len(checked.place(np.zeros((0, 3))))


def test_a_large_place_is_drawn_smaller():
    assert checked.pixels(10, 10, 100) == 100
    assert (190 * checked.pixels(190, 190, 1000)) ** 2 == pytest.approx(40_000_000)


@pytest.mark.parametrize("raw", [b"{", b"\xff", b"[" * 200_000])
def test_text_that_is_no_json(raw):
    with pytest.raises(Broken, match="cannot be read"):
        checked.parse(raw, "x")


# ---- every value in turn

BAD = None, True, -1, .5, 10 ** 30, NAN, INF, "", 'a"\n/../b', [], {}, [[]]


def places(v, at=()):
    yield at
    if isinstance(v, (dict, list)):
        for k in v if isinstance(v, dict) else range(min(len(v), 2)):
            yield from places(v[k], (*at, k))


def put(v, at, new):
    if not at:
        return new
    v = v.copy()
    v[at[0]] = put(v[at[0]], at[1:], new)
    return v


def test_put_changes_one_value():
    v = {"a": [1, {"b": 2}]}
    assert put(v, ("a", 1, "b"), 3) == {"a": [1, {"b": 3}]} and v == {"a": [1, {"b": 2}]}
    assert set(places(v)) == {(), ("a",), ("a", 0), ("a", 1), ("a", 1, "b")}


def every():
    room = [([-9, -1.6, -9], [9, -1.4, 9]), ([-9, -2, -3.2], [9, 3, -3])]
    word = dict(t0=.5, t1=.9, w="here")
    return made.files(made.still(T=made.look((0, 0, 0), (0, -.6, -2)), boxes=room, grid=(32, 24), hit=dict(position=[0, 0, -2], distance=2., surface="wall"), check=dict(world=[0, 0, -2], arkit_px=[199.5, 149.5])),
                      **made.frames((1., np.eye(4), room), (1.1, np.eye(4), None), grid=(16, 12), video=True), events_jsonl=[dict(t=1, type="press", world="w-a", still="0001", hit=dict(position=[0, 0, -2], distance=2.))],
                      poses_jsonl=[dict(t=1)], transcript_jsonl=[dict(t0=0, t1=1, text="here", words=[word])], planes_json=[made.level("p1", -1.4, -3, -3, 3, 3)], pins_json=[dict(t=1., world="w-a", T=EYE, T_refined=EYE)])


def use(files):
    """What the commands do first"""
    s = made.session(files)
    s.marks(), s.floor("w-a"), s.main_world(), rc.convention_error(s)
    st = fusion.Stream(s)
    for r in st.rows:
        st.depth(r), st.camera(r)
    return s


def test_the_capture_that_is_changed_below_is_good():
    s = use(every())
    assert not s.problems and s.floor("w-a") == pytest.approx(-1.4) and len(fusion.Stream(s).rows) == 2


@pytest.mark.parametrize("name", [n for n, v in every().items() if not isinstance(v, bytes)])
def test_every_value_in_turn_becomes_something_else(name):
    """The reader may go on or refuse. It may not stumble: anything but Broken ends this test"""
    was, tried, refused = every(), 0, 0
    for at in places(was[name]):
        if name.endswith(".jsonl") and not at:
            continue                                                       # there is always a list of lines
        for new in BAD:
            tried += 1
            try:
                use(was | {name: put(was[name], at, new)})
            except Broken:
                refused += 1
            except Exception as e:
                pytest.fail(f"{name} {at} = {new!r}: {type(e).__name__} {e}")
    assert refused > .3 * tried > 5
