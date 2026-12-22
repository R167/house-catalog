"""Joins the work of several agents on one house model, and builds it.

usage: join.py HOUSE ZONE... --out DIR [--layer NAME=FILE.glb]...

HOUSE is the folder with house.toml as it was when they began; it stays as it is. ZONE is a folder for each agent, with what it has to say of its part of the house:
  parts.toml   tables that go after those of house.toml: [[part]], [[opening]], [[room]], [[cut]] and so on, and lines for its [materials], [outlines] and [numbers]
  edits.json   changes of what is there, as for build.py --edits; file may be left out, and why added
  runs.json    its stretch of an outline that several agents share: [{"table": "level", "name": "main", "from": [x, y], "to": [x, y], "points": [[x, y], ...]}].
               from and to are corners of that outline as house.toml writes them, in its order; points take the place of these two and of all between them
  layers.toml  edits of the layers that --layer names, as layer.py takes them; each may say layer = "NAME", and a [[part]] has to where there are several
DIR gets house.toml, house.glb, house.json, and NAME.glb for each layer. To take a part from a layer into the house, drop it in layers.toml and describe it under its old name in parts.toml; back, the other way round.
Two agents that change one text, one stretch of an outline, one part or one color stop it, with the names of both; nothing is written then. At the end come the checks of check.py, and the parts that are gone, new, or in another layer.
Exit 1: they do not fit together, the house cannot be built, or check.py finds a fault."""
import argparse
import contextlib
import io
import json
import pathlib
import re
import shutil
import struct
import sys
import tempfile
import tomllib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import build
import check
import glb
import layer
import source
from describe import KEYS, Description
from limits import Mistake

SHARED = ("materials", "outlines", "numbers")  # tables that are there once, to which each zone adds lines
FILES = {"parts.toml", "edits.json", "runs.json", "layers.toml"}


def listed(path, must, may):
    """the rows of a .json file, or none where it is not there"""
    if not path.exists():
        return []
    try:
        rows = json.loads(path.read_text())
    except ValueError as e:
        raise Mistake(f"{path} cannot be read as JSON: {e}")
    if not isinstance(rows, list) or not all(isinstance(r, dict) and must <= set(r) <= must | may for r in rows):
        raise Mistake(f"{path}: write a list of {{{', '.join(sorted(must))}}}; {', '.join(sorted(may))} may be there too")
    return rows


def outline_of(text, row):
    """where the points of a row's outline stand in the text of house.toml, and the points"""
    heads = [m.start() for m in re.finditer(rf"^[ \t]*\[\[[ \t]*{re.escape(row['table'])}[ \t]*\]\]", text, re.M)]
    rows = tomllib.loads(text).get(row["table"], [])
    n = next((k for k, r in enumerate(rows) if row["name"] in (r.get("slug"), r.get("name"))), None) if isinstance(rows, list) else None
    if n is None or len(heads) != len(rows):
        raise Mistake(f"house.toml has no [[{row['table']}]] called {row['name']}")
    if not (key := re.compile(r"^[ \t]*outline[ \t]*=[ \t]*", re.M).search(text, heads[n], heads[n + 1] if n + 1 < len(heads) else len(text))) or not isinstance(points := rows[n]["outline"], list):
        raise Mistake(f"the outline of [[{row['table']}]] {row['name']} is no list of points")
    for end in (m.end() for m in re.compile(r"\]").finditer(text, key.end())):
        try:
            if tomllib.loads("o = " + text[key.end():end])["o"] == points:
                return key.end(), end, points
        except ValueError:
            pass  # not yet its last bracket
    raise Mistake(f"the outline of [[{row['table']}]] {row['name']} cannot be read")


def run_together(text, runs):
    """puts the stretches of all zones into the outlines that they share; runs: (zone, row)"""
    shared = {}
    for zone, r in runs:
        shared.setdefault((r["table"], r["name"]), []).append((zone, r))
    for (table, name), rows in shared.items():
        start, end, points = outline_of(text, rows[0][1])
        taken, count = {}, len(points)
        for zone, r in rows:
            for corner in ("from", "to"):
                if points.count(r[corner]) != 1:
                    raise Mistake(f"{zone}/runs.json: {corner} = {r[corner]} is no corner of [[{table}]] {name}, which has {points}")
            a, b = points.index(r["from"]), points.index(r["to"])
            for k in range((b - a) % count + 1):
                if (at := (a + k) % count) in taken:
                    raise Mistake(f"{taken[at][0]} and {zone} both have the corner {points[at]} of [[{table}]] {name}: agree on whose it is")
                taken[at] = zone, r["points"] if k == 0 else []
        out = [q for at, p in enumerate(points) for q in (taken[at][1] if at in taken else [p])]
        text = text[:start] + json.dumps(out) + text[end:]
    return text


def edited(folder, zones):
    """makes the edits of all zones in the files of folder"""
    began, done = {n: (folder / n).read_text(newline="") for n in source.held(folder)}, []
    for zone in zones:
        for n, e in enumerate(listed(zone / "edits.json", {"old", "new"}, {"file", "why"}), 1):
            name, old = e.get("file", "house.toml"), e["old"]
            at = began.get(name, "").find(old) if old else -1
            if hit := next((z for z, f, a, b in done if z != zone and f == name and at >= 0 and at < b and a < at + len(old)), None):
                raise Mistake(f"{hit} and {zone} both change this text of {name}: {' '.join(old.split())[:120]!r}")
            try:
                source.edit(folder, n, name, old, e["new"])
            except SystemExit as m:
                raise Mistake(f"{zone}/edits.json, {m}")
            if at >= 0:
                done.append((zone, name, at, at + len(old)))


def parted(text):
    """parts.toml without its shared tables, and the lines of those"""
    rest, lines, now = [], {t: [] for t in SHARED}, None
    for line in text.splitlines():
        if head := re.match(r"\s*\[+\s*([A-Za-z_][\w.-]*)\s*\]+\s*(#.*)?$", line):
            now = head[1] if head[1] in SHARED and "[[" not in line else None
            if now:
                continue
        (lines[now] if now else rest).append(line)
    return "\n".join(rest), lines


def appended(text, zones):
    """house.toml with the tables of all zones after its own"""
    try:
        doc = tomllib.loads(text)
    except ValueError as e:
        raise Mistake(f"house.toml, after the edits: {e}")
    known = {(t, r.get("slug") or r.get("name")): "house.toml" for t, rows in doc.items() if isinstance(rows, list) for r in rows}
    said = {(t, k): ("house.toml", v) for t in SHARED for k, v in doc.get(t, {}).items()}
    more, tail = {t: [] for t in SHARED}, []
    for zone in zones:
        if not (path := zone / "parts.toml").exists():
            continue
        try:
            own = tomllib.loads(path.read_text())
        except ValueError as e:
            raise Mistake(f"{path}: {e}")
        if odd := set(own) - (set(KEYS) - {"house"}) - set(SHARED):
            raise Mistake(f"{path}: {', '.join(sorted(odd))} cannot be added; change it with edits.json")
        for t, rows in own.items():
            for k, v in (rows.items() if t in SHARED else ()):
                if (t, k) in said and said[t, k][1] != v:
                    raise Mistake(f"{said[t, k][0]} and {zone} both have {k} in [{t}], and not the same: {said[t, k][1]} and {v}")
                if t == "materials" and (was := build.MATERIALS.get(k)) and list(was) != v:
                    raise Mistake(f"{path}: {k} is a color of build.py, which other parts have too: give yours another name")
            for r in rows if t not in SHARED else ():
                name = r.get("slug") or r.get("name")
                if name and (t, name) in known:
                    raise Mistake(f"{known[t, name]} and {zone} both have a [[{t}]] {name}")
                known[t, name] = zone
        rest, lines = parted(path.read_text())
        tail.append(f"\n# ---- {zone.name}\n{rest}\n")
        for t in SHARED:
            plain = tomllib.loads("\n".join(lines[t]))
            new = {k: v for k, v in plain.items() if (t, k) not in said}
            # Whole, with its comments, or without those that another zone has said already.
            more[t] += lines[t] if len(new) == len(plain) else [f"{json.dumps(k)} = {inline(v)}" for k, v in new.items()]
            said |= {(t, k): (zone, v) for k, v in own.get(t, {}).items() if (t, k) not in said}
    for t, lines in more.items():
        if any(line.strip() for line in lines):
            if head := re.search(rf"^[ \t]*\[[ \t]*{t}[ \t]*\][^\n]*\n", text, re.M):
                text = text[:head.end()] + "\n".join(lines) + "\n" + text[head.end():]
            else:
                tail.append(f"\n[{t}]\n" + "\n".join(lines) + "\n")
    return text.rstrip("\n") + "\n" + "".join(tail)


def inline(v):
    """a value as TOML writes it on one line"""
    return "{" + ", ".join(f"{json.dumps(k)} = {inline(x)}" for k, x in v.items()) + "}" if isinstance(v, dict) else "[" + ", ".join(map(inline, v)) + "]" if isinstance(v, list) else json.dumps(v)


def clashes(before, after):
    """a part that is in two files now, and was not before, would be drawn twice"""
    def twice(files):
        seen = {}
        for file, names in files.items():
            for n in names:
                if n.startswith("feature_"):
                    seen.setdefault(n, []).append(file)
        return {n: files for n, files in seen.items() if len(files) > 1}
    was = twice(before)
    for n, files in twice(after).items():
        if n not in was:
            where = " and in ".join("the house" if f == "house" else f for f in files)
            raise Mistake(f"{glb.clean(n)} is both in {where}: drop it from one of them")


def names_of(h):
    """name -> the names over it, of what was built"""
    def over(n):
        parent = h.nodes[n]["parent"]
        return [*over(parent), parent] if parent else []
    return {n: over(n) for n in h.nodes}


def join(folder, zones, layers, out):
    for z in zones:
        if not z.is_dir() or not any((z / f).exists() for f in FILES):
            raise Mistake(f"{z} is no folder with any of {', '.join(sorted(FILES))}")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise Mistake(f"{out} is not empty; name a new folder")
    with tempfile.TemporaryDirectory() as tmp:
        copy, made = pathlib.Path(tmp).resolve() / "house", pathlib.Path(tmp).resolve() / "out"
        copy.mkdir()
        for p in folder.iterdir():
            if p.is_file() and p.suffix in source.KINDS and p.name not in ("house.json", source.MADE):
                shutil.copyfile(p, copy / p.name)
        runs = [(z, r) for z in zones for r in listed(z / "runs.json", {"table", "name", "from", "to", "points"}, {"why"})]
        text = copy / "house.toml"
        edited(copy, zones)
        text.write_text(appended(run_together(text.read_text(), runs), zones))
        before = build.House(folder)
        before.build()
        with contextlib.redirect_stdout(io.StringIO()) as said:
            now = build.make(copy, made)
        old = {"house": names_of(before), **{n: l.names() for n, l in layers.items()}}
        for z in zones:
            if (path := z / "layers.toml").exists():
                if not layers:
                    raise Mistake(f"{path}: name the layers with --layer")
                layer.change(layers, path, layer.read_edits(path, ["layer"]), now)
        new = {"house": names_of(now), **{n: l.names() for n, l in layers.items()}}
        clashes(old, new)
        for name, l in layers.items():
            l.save(made / f"{name}.glb")
        for p in copy.iterdir():
            shutil.copyfile(p, made / p.name)
        out.mkdir(parents=True, exist_ok=True)
        for p in made.iterdir():
            shutil.copyfile(p, out / p.name)
    print(said.getvalue().replace(str(made), str(out)), end="")
    bad = check.report(out / "house.glb", out / "house.json")
    layer.tell(old, new)
    return not bad


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("folder", type=pathlib.Path, metavar="HOUSE")
    a.add_argument("zones", type=pathlib.Path, nargs="+", metavar="ZONE")
    a.add_argument("--out", type=pathlib.Path, required=True)
    a.add_argument("--layer", action="append", default=[], metavar="NAME=FILE.glb")
    a = a.parse_args()
    layers = {}
    for said in a.layer:
        name, _, path = said.partition("=")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name) or name == "house" or not path or name in layers:
            sys.exit(f"--layer {said}: write NAME=FILE.glb, each name once")
        try:
            layers[name] = layer.Layer(pathlib.Path(path))
        except (OSError, ValueError, KeyError, IndexError, TypeError, struct.error) as e:
            sys.exit(f"{path} cannot be read: {type(e).__name__} {e}")
    sys.exit(not join(a.folder, a.zones, layers, a.out))


if __name__ == "__main__":
    main()
