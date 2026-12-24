"""What agents that work on one walk at the same time share, in the folder of fusion.shared: the walk itself, downloaded once, and results that one leaves for the others.
The cloud of the walk and its floors lie there too; fusion.py and slope.py keep those."""
import contextlib
import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile

import fusion

LIMIT = fusion.WAIT - 60                    # seconds for one download: less than others wait for it


def sum_of(path):
    """sha256 of a file, None where there is none"""
    try:
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    except OSError:
        return None


# ---- the walk

def download(command, sha, to):
    """Runs the curl command and puts what it brings at `to`, once it is whole. command: its words, with None where the file to write to goes"""
    new = to + ".new"
    with contextlib.suppress(FileNotFoundError):
        os.remove(new)                                                      # left by a killed command
    try:
        ended = subprocess.run([new if w is None else w for w in command], timeout=LIMIT).returncode
        if ended == 23:
            raise OSError(0, "curl cannot write there, or the disk is full")
        if ended:
            raise SystemExit(f"not downloaded: curl ended with {ended}. " + ("The address is used or over: call house_download again" if ended == 22 else "Run the same command again"))
        if (got := sum_of(new)) != sha:
            raise SystemExit(f"not kept: the file has the checksum {got}, and not {sha}")
        os.chmod(new, 0o400)                                                # others read the same file
        os.replace(new, to)
    except subprocess.TimeoutExpired:                                       # its own words would show the key
        raise SystemExit(f"not downloaded: curl was not done after {LIMIT // 60} minutes") from None
    finally:
        with contextlib.suppress(OSError):
            os.remove(new)


def fetch(sha, command, say=print):
    """Puts the walk with this checksum where the curl command says, and runs that only if no agent did before"""
    sha, at = sha.lower(), command.index("-o") + 1 if "-o" in command[:-1] else 0
    if not re.fullmatch("[0-9a-f]{64}", sha) or not at or command[0] != "curl":
        raise SystemExit("fetch takes the sha256 of house_download's answer, and then its curl command with the zip to make in place of FILE")
    mine, command = command[at], [*command[:at], None, *command[at + 1:]]
    if os.path.lexists(mine):
        if sum_of(mine) != sha:
            raise SystemExit(f"{mine} is there already, and is another file")
        return say(f"{mine} is there already, with this checksum")
    try:
        say(f"{mine}: {_shared(sha, command, mine, say)}")
    except OSError as e:                                                    # that disk may be full, and the agent's own not
        say(f"not shared with other agents, as {fusion.shared()} cannot be used: {e.strerror}")
        download(command, sha, mine)
        say(f"{mine}: downloaded")


def _shared(sha, command, mine, say):
    folder = fusion.shared()
    stored = os.path.join(folder, f"walk-{sha}.zip")
    fusion.private(folder)
    with fusion.locked(stored) as lock:
        with contextlib.suppress(OSError):                                  # a disk on the network may have no locks
            fusion.taken([lock], say, "another command that downloads the same walk")
        fusion.used(stored)                                                 # before it is read, or another command may delete it meanwhile
        before = sum_of(stored) == sha
        if not before:
            download(command, sha, stored)
        try:
            os.link(stored, mine)
        except OSError:                                                     # it is on another disk. A link there would break when the walk goes here
            _write(mine, lambda new: shutil.copyfile(stored, new))
    fusion.tidy(folder)
    return f"downloaded before and used again: {stored}" if before else f"downloaded, and kept for others: {stored}"


# ---- what an agent leaves for the others: left-WALK-SUM-NAME, and note-WALK-NAME, which says which SUM is the one that holds

def _walk(s):
    return hashlib.sha256(repr(s.contents()).encode()).hexdigest()[:16]


def _write(path, fill):
    """Never half a file under its name. fill: writes what is in it to a path"""
    new = f"{path}.{os.getpid()}.new"
    try:
        fill(new)
        os.replace(new, path)
    finally:
        with contextlib.suppress(OSError):
            os.remove(new)


def _note(path):
    """The note on a result, by the path of the result, and where it lies; (None, None) for any other file. The note is empty where it is gone"""
    folder, name = os.path.split(os.path.realpath(path))
    m = re.fullmatch(r"left-([0-9a-f]{16})-[0-9a-f]{12}-(.+)", name)
    if not m or folder != os.path.realpath(fusion.shared()):
        return None, None
    at = os.path.join(folder, f"note-{m[1]}-{m[2]}")
    try:
        with open(at, encoding="utf-8") as f:
            return json.load(f), at
    except OSError:
        return {}, at


def _outdated(path, sha=None, seen=()):
    """The files that make this one outdated: itself, where it was replaced, changed or is gone, or any that it was made from, also through what other agents left.
    seen: the results that were made from it; one that replaced its own source is fine. A result that holds is marked as used, and its note after it, so that the note goes last."""
    note, at = _note(path)
    if note is None:
        return [] if sum_of(path) == sha else [path]
    if note.get("file") in seen:
        return []
    name = os.path.basename(path)
    if note.get("file") != name or not os.path.exists(path):
        return [path]
    fusion.used(path)
    fusion.used(at)
    return [f for source, was in note["made_from"].items() for f in _outdated(source, was, (*seen, name))]


def leave(s, file, what, made_from=(), say=print):
    """Leaves a copy of a file for the other agents on this walk. made_from: the files it was made from"""
    name, folder, sums = os.path.basename(file), fusion.shared(), {os.path.abspath(f): sum_of(f) for f in (*made_from, file)}
    if gone := [f for f, sha in sums.items() if sha is None]:
        raise SystemExit(f"cannot be read: {', '.join(gone)}")
    if not re.fullmatch(r"[\w.-]+", name):
        raise SystemExit(f"{name!r}: a name of letters, digits, points and dashes")
    sha = sums.pop(os.path.abspath(file))
    fusion.private(folder)
    to = os.path.join(folder, f"left-{_walk(s)}-{sha[:12]}-{name}")
    _write(to, lambda new: shutil.copyfile(file, new))
    if sum_of(to) != sha:
        raise SystemExit(f"{file} was written to meanwhile: leave it once it is done")
    note = dict(file=os.path.basename(to), what=what, made_from=sums, elsewhere={}, at=time.time())
    _write(os.path.join(folder, f"note-{_walk(s)}-{name}"), lambda new: pathlib.Path(new).write_text(json.dumps(note), encoding="utf-8"))
    fusion.tidy(folder)
    say(f"left for the others: {to}")


def _newest(s):
    """The path and the note of each result that was left for this walk and not replaced since"""
    folder = fusion.shared()
    for n in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        path = os.path.join(folder, n)
        if re.fullmatch(rf"left-{_walk(s)}-[0-9a-f]{{12}}-.+", n) and (note := _note(path)[0]).get("file") == n:
            yield path, note


def left(s, say=print):
    """Says what the others left for this walk"""
    none = True
    for path, note in _newest(s):
        none = False
        say(f"{path}\n  {note['what']}; left {time.strftime('%d %b %H:%M', time.localtime(note['at']))}, made from the walk" + "".join(f", {f}" for f in note["made_from"]) + "".join(f", and on another computer {f} (sha256 {sha[:12]}...)" for f, sha in note.get("elsewhere", {}).items()))
        if why := _outdated(path):
            say(f"  OUTDATED: replaced or changed since, or gone: {', '.join(why)}")
    if none:
        say("nobody left anything for this walk")


def check(path):
    """Refuses a result that was left and then replaced by another, and warns of one whose sources have changed. Any other file passes"""
    note, at = _note(path)
    if note is None:
        return
    if note.get("file", os.path.basename(path)) != os.path.basename(path):
        raise SystemExit(f"{path} is OUTDATED, somebody left a newer one: {os.path.join(os.path.dirname(at), note['file'])}")
    if why := _outdated(path):
        print(f"OUTDATED: {path}: replaced or changed since, or gone: {', '.join(why)}", file=sys.stderr)


# ---- the finished files of a walk, for an agent on another computer

def pack(session, out, say=print):
    """Writes one file with what was left for a walk, and the clouds that go with it. session: opens the capture, anew each time, as a drift can be put into it only once"""
    import place
    import sights
    import together
    s = session()
    if os.path.isdir(s.path):
        raise SystemExit("pack takes the zip of the walk: a folder counts as another walk on each computer, and nothing would be found again there")
    results = list(_newest(s))
    if old := [path for path, _ in results if _outdated(path)]:
        raise SystemExit(f"OUTDATED, make it again and leave that first: {', '.join(old)}")
    files, places = [path for path, _ in results], [path for path, _ in results if _is_place(path)]
    for path in places or [None]:
        t = session()
        world = place.load(path, t).world if path else None
        fusion.kept(t, world, say=lambda *_: None)                          # made now where it was deleted
        together.walk(t, "").sights                                         # what `join` knows again in the photos and the video
        for name in fusion.cloud_of(t, world), sights.name_of(t, t.main_world()):
            files += [f for f in (os.path.join(d, name) for d in fusion.folders(t)) if os.path.exists(f)][:1]
    texts = {}
    for path, note in results:
        mine = {f: sha for f, sha in note["made_from"].items() if _note(f)[0] is not None}
        others = {f: sha for f, sha in note["made_from"].items() if f not in mine}
        texts[os.path.basename(_note(path)[1])] = note | dict(made_from={os.path.basename(f): sha for f, sha in mine.items()}, elsewhere=note.get("elsewhere", {}) | others)
    texts["pack.json"] = dict(walk=os.path.basename(s.path), version=fusion.version())      # the last: without it the file is not whole

    def fill(new):
        with tarfile.open(new, "w") as tar:
            for f in dict.fromkeys(files):
                tar.add(f, os.path.basename(f))
            for name, v in texts.items():                                   # the notes after the results: they say that those are there
                info, data = tarfile.TarInfo(name), json.dumps(v).encode()
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    _write(out, fill)
    say(f"{out}: {os.path.getsize(out) / 1e6:.0f} MB, {len(results)} results that were left, and {len(set(files)) - len(results)} files of clouds and of what can be known again in the photos. The zip of the walk is not in it, and is needed there too")
    if not places:
        say("NO PLACE OF THE WALK IS IN IT: if align or walls wrote a walk.npz, leave that first, and pack again")


def _is_place(path):
    try:
        with zipfile.ZipFile(path) as z:
            return {"th.npy", "t.npy"} <= set(z.namelist())
    except (OSError, zipfile.BadZipFile):
        return False


def unpack(packs, say=print):
    """Puts what `pack` wrote on another computer into the shared folder of this one, and says where each result is"""
    folder = fusion.shared()
    fusion.private(folder)
    for pack in packs:
        try:
            with tarfile.open(pack) as tar:
                about, said = _unpacked(tar, folder)
        except (OSError, tarfile.TarError, ValueError, KeyError) as e:
            raise SystemExit(f"{pack} cannot be read or unpacked: {e}. Is it whole, and from roomcapture.py pack?") from None
        for line in said:
            say(f"{about['walk']}: {line}")
        if about["version"] != fusion.version():
            say(f"{about['walk']}: its cloud was made by ANOTHER VERSION of these scripts or of house_capture, so it is MADE AGAIN here. Use the version that packed it")


def _unpacked(tar, folder):
    """Writes the files. Gives what pack.json says of them, and a line for each result"""
    about, said = None, []
    for m in tar:
        if not m.isreg() or not re.fullmatch(r"pack\.json|(left|cloud|sights|note)-[\w.-]+", m.name):
            raise ValueError(f"it holds {m.name[:80]!r}")
        source, to = tar.extractfile(m), os.path.join(folder, m.name)
        if m.name == "pack.json":
            about = json.load(source)
        elif not m.name.startswith("note-"):
            def fill(new):
                with open(new, "wb") as f:
                    shutil.copyfileobj(source, f)
            _write(to, fill)
        else:
            note = json.load(source)
            note["made_from"] = {os.path.join(folder, f): sha for f, sha in note["made_from"].items()}
            result = os.path.join(folder, note["file"])
            have = _note(result)[0]
            if have.get("at", 0) > note["at"]:
                said.append(f"a newer one is here already: {os.path.join(folder, have['file'])}")
                continue
            _write(to, lambda new: pathlib.Path(new).write_text(json.dumps(note), encoding="utf-8"))
            said.append(f"{result}\n  {note['what']}")
    if about is None:
        raise ValueError("its end is missing")
    return about, said
