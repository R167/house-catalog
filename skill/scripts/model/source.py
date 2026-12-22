"""Packs what a house model was made from into one zip, and unpacks such a zip.

usage: source.py pack FOLDER ZIP [--glb GLB] [--also FILE ...]
       source.py unpack ZIP FOLDER

pack builds the model of FOLDER once more and takes the files that the build reads, with fit.toml and readings.*, and no others. It stops if what comes out is
not GLB, by default FOLDER/house.glb: then the folder is not what that model was made from. --also names more files of FOLDER. MADE.json in the zip says with what it was built.
unpack writes into FOLDER, which must be new or empty, and runs nothing. It needs only Python. Both show the inside of a house: keep them out of git."""
import argparse
import contextlib
import hashlib
import json
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import zipfile
import zlib

HERE = pathlib.Path(__file__).resolve().parent
MADE = "MADE.json"
FILES, WHOLE = 500, 64 << 20  # most files of a zip, and bytes of all of them together
# What a description is made of: data, and no code.
KINDS = {".toml", ".json", ".jsonl", ".csv", ".md", ".txt"}
CODE = {".py", ".sh"}  # an older zip may hold a plug-in: it is unpacked to read, and nothing runs it
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def named(name, kinds):
    """a name that can only mean a file inside the folder: not absolute, no `..`, nothing hidden"""
    if len(name) > 200 or ".." in name or not NAME.fullmatch(name):
        sys.exit(f"this name cannot be in the zip: {name[:80]!r}")
    if "__pycache__" in name.lower() or pathlib.PurePosixPath(name).suffix not in kinds:
        sys.exit(f"{name!r} is not a kind of file that belongs in the zip: {', '.join(sorted(kinds))}")
    return name


def bounded(count, size):
    if count > FILES or size > WHOLE:
        sys.exit(f"{count} files with {size} bytes: more than {FILES} files or {WHOLE} bytes")


# ---- edits, here and in the house-builder service
def held(folder):
    """the names of its files"""
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def edit(folder, n, name, old, new):
    """puts new in the one place where old is"""
    if name not in held(folder):
        sys.exit(f"edit {n}: there is no file {name[:80]!r}; there are {', '.join(held(folder))}")
    if not old:
        sys.exit(f"edit {n}: says no text to replace; send a whole file under files")
    text, at, i = (folder / name).read_text(newline=""), [], -1
    while (i := text.find(old, i + 1)) >= 0:  # also where two of them overlap
        at.append(text.count("\n", 0, i) + 1)
    if len(at) > 1:
        sys.exit(f"edit {n}: {name} has this text {len(at)} times, in the lines {', '.join(map(str, at[:10]))}{' and more' * (len(at) > 10)}: add what stands around the one that is meant. Nothing was changed")
    if not at:
        close = " ".join(old.split()) in " ".join(text.split())
        sys.exit(f"edit {n}: {name} does not have this text: {' '.join(old.split())[:80]!r}. {'It is there with other spaces or line breaks: copy it exactly' if close else 'An edit before it may have changed it, or the file is another version'}. Nothing was changed")
    (folder / name).write_text(text.replace(old, new), newline="")


# ---- pack
def build(folder, out):
    """runs build.py on folder, and gives the files under folder that it read"""
    read, watching = set(), True

    def hook(event, args):
        if watching and event == "open" and isinstance(args[0], (str, bytes)) and not (args[2] or 0) & (os.O_WRONLY | os.O_RDWR):
            read.add(os.path.abspath(os.fsdecode(args[0])))

    sys.path.insert(0, str(HERE))
    sys.pycache_prefix = str(out / "cache")  # an old __pycache__ would be read in place of the source
    sys.dont_write_bytecode = True
    import build as builder
    sys.addaudithook(hook)
    was, sys.argv = sys.argv, ["build.py", str(folder), "--out", str(out)]
    try:
        with contextlib.redirect_stdout(sys.stderr):
            builder.main()
    finally:
        sys.argv, watching = was, False
    venv = pathlib.Path(sys.prefix).absolute()
    return {p for p in map(pathlib.Path, read) if p.is_relative_to(folder) and not p.is_relative_to(venv) and p.is_file()}


def made_with():
    """which version of the skill this is: a hash of the scripts, and the commit where there is one"""
    from importlib.metadata import version
    scripts = hashlib.sha256()
    for p in sorted(HERE.glob("*.py")):
        scripts.update(f"{p.name} {sha256(p.read_bytes())}\n".encode())

    def git(*a):
        return subprocess.run(["git", "-C", str(HERE), *a], capture_output=True, text=True, timeout=20).stdout.strip()
    try:
        commit = git("log", "-1", "--format=%H", "--", ".")
        if commit and git("status", "--porcelain", "--", "."):
            commit += " and changes since"
    except (OSError, subprocess.TimeoutExpired):
        commit = ""
    return dict(skill="house-capture", commit=commit, scripts_sha256=scripts.hexdigest(), python=".".join(map(str, sys.version_info[:3])),
                **{name: version(name) for name in ("manifold3d", "numpy", "shapely")})


def pack(folder, zip_path, glb, also):
    folder = folder.resolve()
    glb = glb or folder / "house.glb"
    if not glb.is_file():
        sys.exit(f"there is no {glb}; name the model with --glb")
    want = sha256(glb.read_bytes())
    with tempfile.TemporaryDirectory() as tmp:
        files = build(folder, pathlib.Path(tmp).resolve())
        got = sha256((pathlib.Path(tmp) / "house.glb").read_bytes())
    if got != want:
        sys.exit(f"{folder} does not build {glb}: it gives {got}, and that is {want}")
    files |= {p for p in [folder / "fit.toml", *folder.glob("readings.*")] if p.is_file()}
    files |= {pathlib.Path(os.path.abspath(p)) for p in also}
    held = {}
    for p in sorted(files):
        if not p.is_relative_to(folder) or not p.is_file() or p.resolve() != p:
            sys.exit(f"{p} is no file of {folder}, or a link")
        held[named(p.relative_to(folder).as_posix(), KINDS)] = p.read_bytes()
    held[MADE] = json.dumps(dict(glb_sha256=want, made_with=made_with()), indent=1).encode()
    bounded(len(held), sum(map(len, held.values())))
    with zipfile.ZipFile(zip_path, "w") as z:
        for name, data in held.items():  # without the time, so that the same files give the same zip
            z.writestr(zipfile.ZipInfo(name), data, zipfile.ZIP_DEFLATED)
    print(zip_path, "holds", ", ".join(held))


# ---- unpack
def content(z, member):
    """a file of the zip, by pieces: how large it is said to be is not what it may unpack to"""
    if member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):  # Python unpacks the others without a limit
        sys.exit(f"{member.filename[:80]!r} is packed in a way that pack does not use")
    data = b""
    with z.open(member) as f:
        while len(data) <= member.file_size and (part := f.read(1 << 20)):
            data += part
    if len(data) != member.file_size:
        sys.exit(f"{member.filename[:80]!r} is not as large as the zip says")
    return data


def unpack(zip_path, folder):
    if folder.is_symlink() or folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        sys.exit(f"{folder} is not empty; name a new folder")
    held, seen = {}, set()
    try:
        with zipfile.ZipFile(zip_path) as z:
            members = z.infolist()
            bounded(len(members), sum(m.file_size for m in members))
            for m in members:
                kind = stat.S_IFMT(m.external_attr >> 16)
                if m.is_dir() and kind in (0, stat.S_IFDIR):
                    continue
                if kind not in (0, stat.S_IFREG):
                    sys.exit(f"{m.filename[:80]!r} is a link or no plain file")
                name = named(m.filename, KINDS | CODE)
                if name.lower() in seen:
                    sys.exit(f"{name!r} is in the zip twice")
                seen.add(name.lower())
                held[name] = content(z, m)
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError) as e:
        sys.exit(f"{zip_path} cannot be unpacked: {e}")
    if clash := [n for n in held if any(str(p).lower() in seen for p in pathlib.PurePosixPath(n).parents)]:
        sys.exit(f"{clash[0]!r} is in what is a file itself")
    # Nothing is written before all of it was looked at.
    for name, data in held.items():
        p = folder / name
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "xb") as f:
            f.write(data)
    print(folder, "has", ", ".join(held))
    if MADE in held:
        print(f"{MADE} says with what it was built, and the checksum that house.glb must have.")
    if code := [n for n in held if pathlib.PurePosixPath(n).suffix in CODE]:
        print("There is code in this folder, from before a description was only data:", ", ".join(code) + ". build.py does not run it, and says which commit did.")


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    do = a.add_subparsers(dest="do", required=True)
    p = do.add_parser("pack")
    p.add_argument("folder", type=pathlib.Path)
    p.add_argument("zip", type=pathlib.Path)
    p.add_argument("--glb", type=pathlib.Path)
    p.add_argument("--also", type=pathlib.Path, nargs="*", default=[])
    u = do.add_parser("unpack")
    u.add_argument("zip", type=pathlib.Path)
    u.add_argument("folder", type=pathlib.Path)
    a = a.parse_args()
    if a.do == "pack":
        pack(a.folder, a.zip, a.glb, a.also)
    else:
        unpack(a.zip, a.folder)


if __name__ == "__main__":
    main()
