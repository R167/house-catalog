"""share.py: what agents on one walk have in common. These are about files that several find, so they need a folder; curl is a stand-in."""
import hashlib
import os
import pathlib
import subprocess
import types

import numpy as np
import pytest

import fusion
import missed
import place
import share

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
