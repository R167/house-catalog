"""source.py packs and unpacks what a model was made from; describe.py and limits.py refuse what no description may hold. `python -m pytest`, from skill/.

A zip to unpack is made in memory. A description is read from a folder, so a test of one writes its house.toml."""
import contextlib
import hashlib
import io
import json
import re
import zipfile

import pytest

import build
import limits
import source

BARE = """[house]
name = "Made up"
slug = "made-up"
origin = "nowhere"
[[level]]
name = "main"
floor = 0
top = 8
outline = [[0, 0], [10, 0], [10, 9], [0, 9]]
[[room]]
slug = "a"
name = "A"
conf = "assumed"
level = "main"
ceiling = 8
outline = [[0.5, 0.5], [9.5, 0.5], [9.5, 8.5], [0.5, 8.5]]
"""


@pytest.fixture
def house(tmp_path):
    """A folder with these files, and the house in it built"""
    def made(toml, **files):
        (tmp_path / "house").mkdir(exist_ok=True)
        for name, text in {"house.toml": toml, **{k.replace("_", "."): v for k, v in files.items()}}.items():
            (tmp_path / "house" / name).write_text(text)
        return tmp_path / "house"
    return made


# ---- pack

def test_there_and_back(house, tmp_path, monkeypatch):
    """What the build reads goes in the zip, with the fit and the readings; what comes out of it builds the same model"""
    monkeypatch.setattr(source.sys, "pycache_prefix", None)                # pack sets these two for its whole process
    monkeypatch.setattr(source.sys, "dont_write_bytecode", True)
    toml = BARE.replace("[house]\n", '[house]\nmore = "more.json"\n')
    a = house(toml, more_json='{"words": "from the plan"}', fit_toml="", readings_csv="id\n", readings_jsonl="", old_py="x", photo_jpg="x", notes_md="x")
    build.make(a, a)
    source.pack(a, tmp_path / "a.zip", None, [])
    assert set(zipfile.ZipFile(tmp_path / "a.zip").namelist()) == {"MADE.json", "fit.toml", "house.toml", "more.json", "readings.csv", "readings.jsonl"}
    source.unpack(tmp_path / "a.zip", b := tmp_path / "again")
    build.make(b, b)
    glb = (b / "house.glb").read_bytes()
    assert glb == (a / "house.glb").read_bytes() and json.loads((b / "MADE.json").read_text())["glb_sha256"] == hashlib.sha256(glb).hexdigest()
    with pytest.raises(SystemExit, match="'old.py' is not a kind of file"):
        source.pack(a, tmp_path / "b.zip", None, [a / "old.py"])
    (a / "link.csv").symlink_to(tmp_path / "a.zip")
    for other in (tmp_path / "a.zip", a / "link.csv", a / "none.csv"):
        with pytest.raises(SystemExit, match="is no file of"):
            source.pack(a, tmp_path / "b.zip", None, [other])
    (a / "house.toml").write_text(toml.replace("top = 8", "top = 9"))
    with pytest.raises(SystemExit, match="does not build"):
        source.pack(a, tmp_path / "b.zip", None, [])
    assert not (tmp_path / "b.zip").exists()


# ---- unpack

def zipped(*names, data=b"x", how=zipfile.ZIP_STORED):
    to = io.BytesIO()
    with zipfile.ZipFile(to, "w", how) as z:
        for n in names:
            z.writestr(n, data)
    return to


def link():
    z = zipfile.ZipInfo("link.txt")
    z.external_attr = 0o120777 << 16
    return z


@pytest.mark.parametrize("names, why", [
    (["../x.txt"], "cannot be in the zip"), (["/x.txt"], "cannot be in the zip"), (["a/../../x.txt"], "cannot be in the zip"), ([".x.txt"], "cannot be in the zip"), (["..\\x.txt"], "cannot be in the zip"), (["x" * 201 + ".txt"], "cannot be in the zip"),
    ([link()], "is a link"), (["x.txt", "X.txt"], "twice"), (["x.txt", "x.txt/y.txt"], "a file itself"), ([f"f{i}.txt" for i in range(501)], "501 files"),
    (["shed.pyc"], "not a kind of file"), (["shed.so"], "not a kind of file"), (["shed.PYC"], "not a kind of file"), (["plugin.py", "__pycache__/plugin.txt"], "not a kind of file"), (["__PYCACHE__/x.py"], "not a kind of file")])
def test_a_zip_that_nobody_should_unpack(tmp_path, names, why):
    with pytest.raises(SystemExit, match=why):
        source.unpack(zipped(*names), tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("count, size", [(501, 0), (1, (64 << 20) + 1)])
def test_too_many_or_too_large(count, size):
    source.bounded(500, 64 << 20)
    with pytest.raises(SystemExit, match="more than"):
        source.bounded(count, size)


def test_files_that_are_not_what_the_zip_says(tmp_path):
    size = 70_000
    large = zipped("x.txt", data=bytes(size), how=zipfile.ZIP_DEFLATED).getvalue()
    for bad in (large.replace(size.to_bytes(4, "little"), (9).to_bytes(4, "little")), large.replace(size.to_bytes(4, "little"), (size + 9).to_bytes(4, "little")), large[:-30], zipped("x.txt", how=zipfile.ZIP_BZIP2).getvalue()):
        with pytest.raises(SystemExit):
            source.unpack(io.BytesIO(bad), tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_a_folder_that_has_something_in_it(tmp_path):
    (tmp_path / "y").write_text("y")
    with pytest.raises(SystemExit, match="not empty"):
        source.unpack(zipped("x.txt"), tmp_path)


# ---- code, from before a description was only data

@pytest.mark.parametrize("made, said", [(json.dumps(dict(glb_sha256="", made_with=dict(commit="0123456789" * 4 + " and changes since"))), "0123456789" * 4), ("[]", "does not name")])
def test_a_plug_in_is_named_and_not_run(house, made, said):
    """with the commit that built it, or that nothing says which"""
    folder = house(BARE.replace("[house]\n", '[house]\nplugin = "plugin.py"\n'), plugin_py="raise ValueError('it ran')", MADE_json=made)
    with pytest.raises(SystemExit, match="names a plug-in, 'plugin.py'") as e:
        build.House(folder)
    assert said in str(e.value)


def test_code_is_unpacked_to_read(house, tmp_path, capsys):
    source.unpack(zipped("house.toml", "plugin.py", "solids.py", "run.sh"), tmp_path / "out")
    assert re.search("There is code in this folder.*: plugin.py, solids.py, run.sh", capsys.readouterr().out)
    folder = house(BARE, solids_py="raise ValueError('it ran')", build_py="raise ValueError('it ran')")
    build.House(folder).build()                                            # the code beside it is not looked at


# ---- too much: a slip in a distance or a count ends in one line, and soon

def part(solid):
    return f'\n[[part]]\nname = "feature_x"\nsolid = [{solid}]\n'


def nested(deep):
    out = "[[0, 0], [1, 0], [1, 1]]"
    for _ in range(deep):
        out = f"{{of = {out}}}"
    return out


SLAB = '\n[[outdoor]]\nslug = "terrace"\nname = "Terrace"\nlevel = "main"\nz = 0\nconf = "assumed"\noutline = [[0, -9], [9, -9], [9, -1], [0, -1]]\n'
JOISTS = SLAB + '[[deck]]\nof = "terrace"\nconf = "assumed"\njoists = {at = {from = 0, apart = %s}, under = -1}\n'
DOUBLED = "\n[outlines]\n" + "".join(f'o{i} = {{of = "o{i + 1}", also = ["o{i + 1}"]}}\n' for i in range(15)) + "o15 = [[0, 0], [1, 0], [1, 1]]\n"


@pytest.mark.parametrize("what, more", [
    ("copies", part("{box = [0, 1, 0, 1, 0, 1], repeat = {step = [2, 0, 0], count = 1000000000}}")), ("copies", JOISTS % "0.000001"), ("distance", JOISTS % "0"),
    ("triangles", part(f"{{prism = [{', '.join(f'[{i}, {i * i / 1000}]' for i in range(1, 1500))}], z = [0, 1], repeat = {{step = [0, 0, 2], count = 1900}}}}")),
    ("feet", part("{box = [0, 1e9, 0, 1, 0, 1]}")), ("feet", part("{box = [0, nan, 0, 1, 0, 1]}")), ("letters in one number", part(f'{{box = [0, "{"1+" * 400}1", 0, 1, 0, 1]}}')), ("divides by nothing", part('{box = [0, "1/0", 0, 1, 0, 1]}')),
    ("outlines inside each other", part(f"{{prism = {nested(45)}, z = [0, 1]}}")), ("outlines in one outline", DOUBLED + part('{prism = "o0", z = [0, 1]}')),
    ("heights in one sheet", part(f"{{sheet = {{x = {list(range(200))}, y = {list(range(200))}, z = [[0]], thick = 1}}}}")), ("points in one outline", part(f"{{hull = {[[i, 0, 0] for i in range(6000)]}}}")),
    ("rows", part("{box = [0, 1, 0, 1, 0, 1]}") * 5001), ("bytes", "#" * (5 << 20))], ids=lambda v: v[:12].strip())
def test_too_much(house, what, more):
    with pytest.raises(limits.Mistake, match=what):
        build.House(house(BARE + more)).build()


def test_too_many_parts(monkeypatch, house):
    monkeypatch.setitem(limits.MOST, "parts", 3)
    with pytest.raises(limits.Mistake, match="parts"):
        build.House(house(BARE)).build()


def test_as_much_as_is_allowed():
    assert limits.within("feet", 10_000, "x") == 10_000
    for v in (10_001, float("nan")):
        with pytest.raises(limits.Mistake, match="x: .* feet"):
            limits.within("feet", v, "x")
