"""share.py: what agents on one walk have in common. These are about files that several find, so they need a folder; curl is a stand-in."""
import contextlib
import hashlib
import os
import pathlib
import subprocess
import tarfile
import types

import numpy as np
import pytest

import fusion
import made
import missed
import place
import share
import sights
import together

WALK = b"a whole walk"
SHA = hashlib.sha256(WALK).hexdigest()


@pytest.fixture
def curl(monkeypatch):
    """What curl brings, how it ends, and where it wrote to each time"""
    c = types.SimpleNamespace(brings=WALK, ends=0, ran=[], full=None)

    def run(command, timeout):
        to = command[command.index("-o") + 1]
        c.ran.append(to)
        assert 0 < timeout < fusion.WAIT                                     # who waits for the lock waits longer
        if c.full and to.startswith(c.full):
            return types.SimpleNamespace(returncode=23)
        with open(to, "wb") as f:
            f.write(c.brings)
        if c.ends == "late":
            raise subprocess.TimeoutExpired(command, timeout)
        return types.SimpleNamespace(returncode=c.ends)
    monkeypatch.setattr(share.subprocess, "run", run)
    return c


def words(to):
    return ["curl", "-gfsS", "-H", "Authorization: Bearer key", "-o", str(to), "https://example.com/files"]


def test_a_walk_is_downloaded_once(curl, tmp_path):
    said = []
    for name in ("a.zip", "b.zip", "b.zip"):
        share.fetch(SHA, words(tmp_path / name), said.append)
    a, b = tmp_path / "a.zip", tmp_path / "b.zip"
    assert len(curl.ran) == 1 and b.read_bytes() == WALK and a.samefile(b)                       # one file on the disk
    assert "kept for others" in said[0] and "used again" in said[1] and fusion.shared() in said[1] and "there already" in said[2]


def test_who_waited_takes_the_walk_that_the_other_downloaded(curl, tmp_path, monkeypatch):
    """the other one finishes while this one waits for the lock"""
    share.fetch(SHA, words(tmp_path / "a.zip"), len)
    stored = os.path.join(fusion.shared(), f"walk-{SHA}.zip")
    os.remove(stored)
    monkeypatch.setattr(fusion, "taken", lambda *_: os.link(tmp_path / "a.zip", stored))
    share.fetch(SHA, words(tmp_path / "b.zip"), len)
    assert len(curl.ran) == 1


def test_on_another_disk_the_walk_is_copied(curl, tmp_path, monkeypatch):
    def link(*_):
        raise OSError(18, "Cross-device link")
    monkeypatch.setattr(share.os, "link", link)
    share.fetch(SHA, words(tmp_path / "a.zip"), len)
    assert os.listdir(tmp_path) == ["a.zip"] and not (tmp_path / "a.zip").is_symlink() and (tmp_path / "a.zip").read_bytes() == WALK


@pytest.mark.parametrize("brings, ends, why", [(b"half", 0, "checksum"), (WALK, 22, "call house_download again"), (b"", 18, "same command again"), (b"half", "late", "not done after")])
def test_nothing_is_kept_of_a_download_that_failed(curl, tmp_path, brings, ends, why):
    curl.brings, curl.ends = brings, ends
    with pytest.raises(SystemExit, match=why) as e:
        share.fetch(SHA, words(tmp_path / "a.zip"), len)
    assert "key" not in str(e.value) and [f for f in os.listdir(fusion.shared()) if not f.endswith(".lock")] == [] and os.listdir(tmp_path) == []


def test_a_stored_walk_that_was_changed_is_downloaded_again(curl, tmp_path):
    share.fetch(SHA, words(tmp_path / "a.zip"), len)
    os.chmod(tmp_path / "a.zip", 0o600)
    (tmp_path / "a.zip").write_bytes(b"other")
    share.fetch(SHA, words(tmp_path / "b.zip"), len)
    assert len(curl.ran) == 2 and (tmp_path / "b.zip").read_bytes() == WALK


def test_another_file_is_not_written_over(curl, tmp_path):
    (tmp_path / "a.zip").write_text("mine")
    with pytest.raises(SystemExit, match="another file"):
        share.fetch(SHA, words(tmp_path / "a.zip"), len)
    assert not curl.ran and (tmp_path / "a.zip").read_text() == "mine"


@pytest.mark.parametrize("sha, command", [("12", words("a")), (SHA, []), (SHA, ["curl", "x", "-o"]), (SHA, ["rm", "-o", "a", "b"])])
def test_what_fetch_does_not_run(curl, sha, command):
    with pytest.raises(SystemExit, match="fetch takes"):
        share.fetch(sha, command, len)
    assert not curl.ran


def test_where_nothing_can_be_shared_the_walk_is_still_downloaded(curl, tmp_path, monkeypatch):
    (tmp_path / "file").write_text("")
    monkeypatch.setenv("HOUSE_CAPTURE_CACHE", str(tmp_path / "file" / "none"))
    said = []
    share.fetch(SHA, words(tmp_path / "a.zip"), said.append)
    assert (tmp_path / "a.zip").read_bytes() == WALK and "not shared" in said[0]


def test_a_full_shared_disk_does_not_stop_the_download(curl, tmp_path):
    curl.full, said = fusion.shared(), []
    share.fetch(SHA, words(tmp_path / "a.zip"), said.append)
    assert (tmp_path / "a.zip").read_bytes() == WALK and "not shared" in said[0] and len(curl.ran) == 2


def test_a_stored_walk_is_marked_as_used_before_it_is_read(curl, tmp_path, monkeypatch):
    """as another command may tidy meanwhile"""
    share.fetch(SHA, words(tmp_path / "a.zip"), len)
    os.remove(tmp_path / "a.zip")
    stored, real = os.path.join(fusion.shared(), f"walk-{SHA}.zip"), share.sum_of
    os.utime(stored, (1, 1))

    def sum_of(path):
        fusion.tidy(fusion.shared())
        return real(path)
    monkeypatch.setattr(share, "sum_of", sum_of)
    share.fetch(SHA, words(tmp_path / "b.zip"), len)
    assert len(curl.ran) == 1 and (tmp_path / "b.zip").read_bytes() == WALK


@pytest.mark.parametrize("command", ["fetch", "leave"])
def test_what_is_old_goes_when_something_is_added(curl, leaves, tmp_path, command):
    leaves(.5)
    old = pathlib.Path(fusion.shared(), "cloud-old.npz")
    old.write_text("")
    os.utime(old, (1, 1))
    share.fetch(SHA, words(tmp_path / "a.zip"), len) if command == "fetch" else leaves(.6)
    assert not old.exists()


# ---- what an agent leaves

@pytest.fixture
def leaves(tmp_path):
    """leaves(turn, name, sources): an agent leaves the place it found, made from house.glb if nothing else is said; gives its path"""
    s = types.SimpleNamespace(contents=lambda: [("depth.bin", 5, 7)])
    (tmp_path / "house.glb").write_text("a house")

    def leave(turn, name="walk.npz", sources=(tmp_path / "house.glb",)):
        np.savez(tmp_path / name, th=turn, t=[1., 2., 3.])
        said = []
        share.leave(s, str(tmp_path / name), "drift put right", list(map(str, sources)), said.append)
        return said[0].removeprefix("left for the others: ")
    leave.walk = s
    return leave


def list_of(s):
    said = []
    share.left(s, said.append)
    return "\n".join(said)


def test_the_others_find_what_was_left_and_what_it_was_made_from(leaves, tmp_path):
    path = leaves(.5)
    said = list_of(leaves.walk)
    assert path in said and "drift put right" in said and str(tmp_path / "house.glb") in said and "OUTDATED" not in said
    assert place.load(path).turn == .5
    assert "nobody left" in list_of(types.SimpleNamespace(contents=lambda: [("depth.bin", 5, 8)]))      # another walk


def test_one_that_was_replaced_is_refused_and_names_the_new_one(leaves):
    old, new = leaves(.5), leaves(.6)
    with pytest.raises(SystemExit, match="OUTDATED") as e:
        place.load(old)
    assert new in str(e.value) and place.load(new).turn == .6
    assert new in list_of(leaves.walk) and old not in list_of(leaves.walk)
    with pytest.raises(SystemExit, match="OUTDATED"):                       # missed.py reads such a file by itself
        list(missed.clouds([old]))


def test_what_was_made_from_a_replaced_one_is_outdated_too(leaves, capsys):
    """through one between them, and until each is made again"""
    first = leaves(.5)
    kitchen = leaves(1., "kitchen.npz", [first])
    sink = leaves(2., "sink.npz", [kitchen])
    assert "OUTDATED" not in list_of(leaves.walk)
    second = leaves(.6)
    place.load(sink)
    assert first in capsys.readouterr().err and list_of(leaves.walk).count("OUTDATED") == 2
    leaves(2., "sink.npz", [leaves(1.5, "kitchen.npz", [second])])
    assert "OUTDATED" not in list_of(leaves.walk)


def test_one_made_from_the_one_that_it_replaces_is_not_outdated(leaves):
    """also when that is gone"""
    first = leaves(.5)
    leaves(.6, sources=[first])
    assert "OUTDATED" not in list_of(leaves.walk)
    os.remove(first)
    assert "OUTDATED" not in list_of(leaves.walk)


def test_what_is_used_stays_with_its_note_and_its_sources(leaves):
    first = leaves(.5)
    kitchen = leaves(1., "kitchen.npz", [first])
    files = [os.path.join(fusion.shared(), n) for n in os.listdir(fusion.shared())]
    for f in files:
        os.utime(f, (1, 1))
    place.load(kitchen)
    fusion.tidy(fusion.shared())
    assert len(files) == 4 and all(map(os.path.exists, files))


def test_a_result_may_have_any_ending(leaves, tmp_path):
    (tmp_path / "walls.json").write_text("[]")
    share.leave(leaves.walk, str(tmp_path / "walls.json"), "the walls", say=len)
    assert "walls.json" in list_of(leaves.walk) and "the walls" in list_of(leaves.walk)


def test_one_whose_model_was_changed_is_marked(leaves, tmp_path, capsys):
    path = leaves(.5)
    (tmp_path / "house.glb").write_text("another house")
    assert "OUTDATED" in list_of(leaves.walk)
    place.load(path)
    said = capsys.readouterr()
    assert "OUTDATED" in said.err and "house.glb" in said.err and not said.out      # what a command answers stays as it is


def test_what_cannot_be_read_is_not_left(leaves, tmp_path):
    with pytest.raises(SystemExit, match="none.glb"):
        share.leave(leaves.walk, str(tmp_path / "house.glb"), "x", [str(tmp_path / "none.glb")], len)
    assert "nobody left" in list_of(leaves.walk)


# ---- the finished files of a walk, for an agent on another computer

@pytest.fixture
def away(tmp_path, monkeypatch):
    """A walk that slid, with its place left on one computer. away.move(): from then on this is another computer. away.made: how often a cloud was made"""
    a = types.SimpleNamespace(made=[], pack=str(tmp_path / "walk.tar"), zip=str(tmp_path / "a" / "first.zip"))
    monkeypatch.setattr(fusion, "fuse", lambda s, world, **_: a.made.append(world) or dict(p=np.ones((1, 3)), n=np.ones((1, 3)), maps=np.ones(1)))
    monkeypatch.setattr(fusion, "turn", lambda say: contextlib.nullcontext())

    def session():
        s = made.capture()
        s.path = a.zip
        return s

    def move():
        monkeypatch.setenv("HOUSE_CAPTURE_CACHE", str(tmp_path / "other"))
        a.zip = str(tmp_path / "b" / "renamed.zip")

    def leave(turn=.5):
        (tmp_path / "house.glb").write_text("a house")
        np.savez(tmp_path / "walk.npz", th=turn, t=[1., 2., 3.], held="xyz", capture=session().info["id"], world="w-a", drift=[[0., 0, 0, 0, 0], [9, 1, 0, 0, 0]])
        share.leave(session(), str(tmp_path / "walk.npz"), "drift put right", [str(tmp_path / "house.glb")], len)
    a.session, a.move, a.leave = session, move, leave
    leave()
    return a


def unpacked(away):
    said = []
    share.unpack([away.pack], said.append)
    return "\n".join(said)


def test_a_cloud_that_came_along_is_not_made_again(away, capsys):
    share.pack(away.session, away.pack, len)
    assert away.made == ["w-a"]
    away.move()
    path = unpacked(away).split("first.zip: ")[1].splitlines()[0]
    s = away.session()
    assert place.load(path, s).turn == .5 and s.drift is not None
    fusion.kept(s, say=len)
    assert away.made == ["w-a"]
    s = away.session()                                                     # laid elsewhere by join: the same moves, so the same cloud
    s.bend(place.load(path).moved(2., [7, 8, 9], "xyz"))
    fusion.kept(s, say=len)
    assert away.made == ["w-a"]
    said = list_of(away.session())
    assert path in said and "on another computer" in said and "house.glb" in said and "OUTDATED" not in said + capsys.readouterr().err


def test_a_result_and_what_it_was_made_from_come_along(away, tmp_path):
    """kitchen was made from the place that was left: when that is replaced there too, it is outdated"""
    path = next(p for p, _ in share._newest(away.session()))
    (tmp_path / "kitchen.json").write_text("[]")
    share.leave(away.session(), str(tmp_path / "kitchen.json"), "the kitchen", [path], len)
    share.pack(away.session, away.pack, len)
    away.move()
    unpacked(away)
    said = list_of(away.session())
    assert "OUTDATED" not in said and said.count("on another computer") == 1       # of house.glb: the place is here
    away.leave(.6)
    assert "OUTDATED" in list_of(away.session())
    assert "a newer one is here already" in unpacked(away)
    assert len([1 for p, _ in share._newest(away.session()) if p.endswith("walk.npz")]) == 1


def test_what_is_outdated_is_not_packed(away, tmp_path):
    (tmp_path / "house.glb").write_text("another house")
    with pytest.raises(SystemExit, match="OUTDATED"):
        share.pack(away.session, away.pack, len)
    assert not os.path.exists(away.pack)


def test_another_version_says_that_it_makes_the_cloud_again(away, monkeypatch):
    share.pack(away.session, away.pack, len)
    away.move()
    assert "MADE AGAIN" not in unpacked(away)
    monkeypatch.setattr(fusion, "house_capture", types.SimpleNamespace(__version__="another"))
    assert "MADE AGAIN" in unpacked(away)


def test_what_can_be_known_again_goes_along(away, monkeypatch):
    """so that the agent that joins the walks does not look through all photos again"""
    asked = []
    look = lambda t, name: types.SimpleNamespace(sights=sights.kept(t, t.main_world(), lambda: asked.append(1) or sights.Sights()))
    monkeypatch.setattr(together, "walk", look)
    share.pack(away.session, away.pack, len)
    away.move()
    path = unpacked(away).split("first.zip: ")[1].splitlines()[0]
    s = away.session()
    place.load(path, s)                                                    # as join has it from --place
    look(s, "")
    assert len(asked) == 1


def test_without_a_place_the_cloud_goes_as_the_phone_had_it(tmp_path, monkeypatch, away):
    away.move()                                                            # nobody left anything here
    said = []
    share.pack(away.session, away.pack, said.append)
    with tarfile.open(away.pack) as t:
        assert [n[:5] for n in t.getnames()] == ["cloud", "pack."] and "NO PLACE" in said[-1]


@pytest.mark.parametrize("name", ["../left-x", "/left-x", "left-a/b", "house.glb"])
def test_a_pack_with_other_files_is_refused(tmp_path, name):
    with tarfile.open(tmp_path / "p.tar", "w") as t:
        t.addfile(tarfile.TarInfo(name))
    with pytest.raises(SystemExit, match="it holds"):
        share.unpack([str(tmp_path / "p.tar")], len)
    assert os.listdir(fusion.shared()) == []


def test_a_pack_that_was_cut_off_is_refused(away, tmp_path):
    share.pack(away.session, away.pack, len)
    with tarfile.open(away.pack) as t, tarfile.open(tmp_path / "cut.tar", "w") as cut:
        for m in t.getmembers()[:-1]:
            cut.addfile(m, t.extractfile(m))
    with pytest.raises(SystemExit, match="its end is missing"):
        share.unpack([str(tmp_path / "cut.tar")], len)
