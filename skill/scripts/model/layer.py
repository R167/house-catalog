"""Changes a layer of a house model, such as its furniture or its equipment: a .glb whose parts nobody describes in house.toml.

usage: layer.py LAYER.glb EDITS.toml --out NEW.glb [--house FOLDER]

EDITS.toml holds, each as often as needed; lengths are feet, in the frame of house.toml:
  [[drop]]   part                    takes it out, with all that is under it
  [[move]]   part, by = [x, y, z]    moves it, with all that is under it
  [[take]]   part, box = [x0, x1, y0, y1, z0, z1]    takes the loose pieces out of its meshes that lie wholly in the box
  [[part]]   name, parent, solid, material, less     puts a new one in, as in house.toml; this needs --house, the folder with house.toml, whose names and materials it may use
  [materials]                        colors for those
They are made in this order, whatever theirs in the file: a box of [[take]] is where the pieces are before any [[move]].
part is a regular expression that has to fit the whole name. Each edit has to fit something, or nothing is written. Any of them may have why.
What no part shows any more, such as a picture, is left out of NEW.glb. At the end it lists the parts that are gone and new.
join.py does the same for several agents at once, and for what goes from a layer into house.toml or back."""
import argparse
import copy
import json
import pathlib
import re
import struct
import sys
import tomllib

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import glb
from limits import Mistake

TABLES = {"drop": ({"part"}, set()), "move": ({"part", "by"}, set()), "take": ({"part", "box"}, set()), "part": ({"name", "parent", "solid"}, {"material", "less"})}  # what each must have, and may

FRAME = ("house_", "level_", "room_", "site", "roof")  # what every file of a house has, to hold the parts


class Layer:
    """a .glb in pieces: its nodes, and for each mesh its primitives with their numbers read"""

    def __init__(self, path):
        self.path = path
        self.doc, data = glb.opened(path)
        if odd := [k for k in ("skins", "animations", "extensionsRequired") if self.doc.get(k)]:
            raise Mistake(f"{path}: it has {glb.clean(', '.join(odd))}, which layer.py would lose")
        self.nodes, self.meshes = self.doc["nodes"], []
        for m in self.doc.get("meshes", []):
            rows = []
            for p in m["primitives"]:
                if p.get("mode", 4) != 4 or p.get("targets") or p.get("extensions"):
                    raise Mistake(f"{path}: a mesh has lines, shapes that change or an extension, which layer.py would lose")
                points = {k: np.array(glb.values(path, self.doc, data, i)) for k, i in p["attributes"].items()}
                count = len(points["POSITION"])
                index = np.array(glb.values(path, self.doc, data, p["indices"])).reshape(-1, 3).astype(int) if "indices" in p else np.arange(count).reshape(-1, 3)
                rows.append(dict(points=points, index=index, material=p.get("material")))
            self.meshes.append(rows)
        self.images = []
        for i in self.doc.get("images", []):
            if "bufferView" not in i:
                raise Mistake(f"{path}: a picture is not in the file itself")
            v = self.doc["bufferViews"][i["bufferView"]]
            self.images.append(data[v.get("byteOffset", 0):v.get("byteOffset", 0) + v["byteLength"]])
        self.bare = {i for i, n in enumerate(self.nodes) if "mesh" not in n and not n.get("children")}
        self.over = {c: i for i, n in enumerate(self.nodes) for c in n.get("children", [])}

    def names(self):
        """name -> the names of the nodes over it"""
        out = {}

        def walk(i, chain):
            name = self.nodes[i].get("name", f"node {i}")
            out[name] = chain
            for c in self.nodes[i].get("children", []):
                walk(c, [*chain, name])
        for r in self.roots():
            walk(r, [])
        return out

    def roots(self):
        return self.doc["scenes"][self.doc.get("scene", 0)]["nodes"]

    def place(self, i):
        """the matrix of a node, those over it included"""
        m = glb.placed(self.nodes[i])
        while i in self.over:
            i = self.over[i]
            m = glb.placed(self.nodes[i]) @ m
        return m

    def found(self, pattern):
        """the nodes whose name fits, and all under them, each once"""
        try:
            todo = [i for i, n in enumerate(self.nodes) if re.fullmatch(pattern, n.get("name", ""))]
        except re.error as e:
            raise Mistake(f"part = {pattern!r} is no regular expression: {e}")
        out = []
        while todo:
            if (i := todo.pop()) not in out:
                out.append(i)
                todo += self.nodes[i].get("children", [])
        return out

    def own(self, i):
        """the primitives of a node to change; a mesh that other nodes show too stays as it is for them"""
        n = self.nodes[i]
        self.meshes.append(copy.deepcopy(self.meshes[n["mesh"]]))
        n["mesh"] = len(self.meshes) - 1
        return self.meshes[-1]

    def tidy(self):
        """takes out what only held parts that are gone now"""
        while dead := {i for i, n in enumerate(self.nodes) if n and i not in self.bare and "mesh" not in n and not n.get("children") and not n.get("name", "").startswith(FRAME)}:
            self.unhang(dead)

    def unhang(self, gone):
        for n in self.nodes:
            if "children" in n:
                n["children"] = [c for c in n["children"] if c not in gone]
        scene = self.doc["scenes"][self.doc.get("scene", 0)]
        scene["nodes"] = [r for r in scene["nodes"] if r not in gone]
        for i in gone:  # so that no later edit finds it
            self.nodes[i] = {}

    # ---- the edits: each gives how much it did
    def drop(self, e):
        gone = set(self.found(e["part"]))
        self.unhang(gone)
        self.tidy()
        return len(gone)

    def move(self, e):
        x, y, z = numbers(e["by"], 3, "by = [x, y, z]")
        found = self.found(e["part"])
        for i in found:  # into the points: a program that reads only those sees it too
            if "mesh" in self.nodes[i]:
                by = np.linalg.solve(self.place(i)[:3, :3], np.array([x, z, -y]) * glb.FOOT)
                for p in self.own(i):
                    p["points"]["POSITION"] = p["points"]["POSITION"] + by
        return len(found)

    def take(self, e):
        from scipy.sparse import coo_matrix
        from scipy.sparse.csgraph import connected_components
        x0, x1, y0, y1, z0, z1 = numbers(e["box"], 6, "box = [x0, x1, y0, y1, z0, z1]")
        gone = 0
        for i in [i for i in self.found(e["part"]) if "mesh" in self.nodes[i]]:
            place, keep = self.place(i), []
            for p in self.own(i):
                at = (p["points"]["POSITION"] @ place[:3, :3].T + place[:3, 3]) / glb.FOOT
                at = np.c_[at[:, 0], -at[:, 2], at[:, 1]]
                same = np.unique(np.round(at, 3), axis=0, return_inverse=True)[1].ravel()  # corners at one place are one, whatever their normals
                a, b, c = same[p["index"]].T
                piece = connected_components(coo_matrix((np.ones(2 * len(a)), (np.r_[a, b], np.r_[b, c])), shape=(same.max() + 1,) * 2), directed=False)[1][same]
                out = ((at < [x0, y0, z0]) | (at > [x1, y1, z1])).any(1)
                used = np.zeros(len(at), bool)
                used[p["index"]] = True
                stays = np.isin(piece, piece[out & used])[p["index"][:, 0]]
                gone += int((~stays).sum())
                if stays.any():
                    keep.append(dict(p, index=p["index"][stays]))
            if keep:
                self.meshes[-1][:] = keep
            else:
                del self.nodes[i]["mesh"]
        self.tidy()
        return gone

    def add(self, name, parent, solid, material, rgb):
        import solids as S
        names = [n.get("name") for n in self.nodes]
        if name in names:
            raise Mistake(f"{self.path}: there is a {name} already; drop it first")
        if parent not in names:
            raise Mistake(f"{name}: {self.path} has no {parent} to put it in; there are {', '.join(glb.clean(n) for n in names if n and n.startswith(('level_', 'room_', 'site')))}")
        if solid.is_empty():
            raise Mistake(f"{name}: nothing is left of its solid")
        over = names.index(parent)
        points, normals, index = glb.flat(*S.to_mesh(solid))
        place = self.place(over)
        points, normals = (points - place[:3, 3]) @ np.linalg.inv(place[:3, :3]).T, normals @ place[:3, :3]
        normals /= np.linalg.norm(normals, axis=1)[:, None]
        materials = self.doc.setdefault("materials", [])
        materials.append(glb.painted(material, rgb, .35 if material == "glass" else 1.))
        self.meshes.append([dict(points=dict(POSITION=points, NORMAL=normals), index=index.reshape(-1, 3), material=len(materials) - 1)])
        self.nodes.append(dict(name=name, mesh=len(self.meshes) - 1))
        self.nodes[over].setdefault("children", []).append(len(self.nodes) - 1)
        self.over[len(self.nodes) - 1] = over

    # ---- the file
    def save(self, path):
        """writes what is still shown, and nothing else"""
        order = []

        def walk(i):
            order.append(i)
            for c in self.nodes[i].get("children", []):
                walk(c)
        for r in self.roots():
            walk(r)
        new = {old: k for k, old in enumerate(order)}
        nodes = [{**{k: v for k, v in self.nodes[i].items() if k != "children"}, **({"children": [new[c] for c in self.nodes[i]["children"]]} if self.nodes[i].get("children") else {})} for i in order]
        w, meshes, materials = glb.Writer(), {}, {}
        for n in nodes:
            if "mesh" in n:
                if n["mesh"] not in meshes:
                    meshes[n["mesh"]] = len(w.meshes)
                    rows = []
                    for p in self.meshes[n["mesh"]]:
                        used, index = np.unique(p["index"], return_inverse=True)
                        rows.append(w.primitive({k: v[used] for k, v in p["points"].items()}, index.ravel(), None if p["material"] is None else materials.setdefault(p["material"], len(materials))))
                    w.meshes.append(dict(primitives=rows))
                n["mesh"] = meshes[n["mesh"]]
        more = {}
        w.nodes, w.materials = nodes, [copy.deepcopy(self.doc["materials"][m]) for m in materials]
        textures, images = {}, {}
        for m in w.materials:
            for t in shown(m):
                t["index"] = textures.setdefault(t["index"], len(textures))
        if textures:
            more["textures"] = [{**self.doc["textures"][t]} for t in textures]
            for t in more["textures"]:
                if "source" not in t:
                    raise Mistake(f"{self.path}: a picture is of a kind that layer.py would lose")
                t["source"] = images.setdefault(t["source"], len(images))
            more["images"] = [{**self.doc["images"][i], "bufferView": w.view(self.images[i])} for i in images]
            if "samplers" in self.doc:
                more["samplers"] = self.doc["samplers"]
        if "extensionsUsed" in self.doc:
            more["extensionsUsed"] = self.doc["extensionsUsed"]
        w.write(path, dict(asset=self.doc["asset"], scene=0, scenes=[{**self.doc["scenes"][self.doc.get("scene", 0)], "nodes": [new[r] for r in self.roots()]}], **more))


def shown(m):
    """the places in a material that name a texture"""
    for k, v in m.items():
        if isinstance(v, dict):
            if k.endswith("Texture") and "index" in v:
                yield v
            else:
                yield from shown(v)


def numbers(v, count, form):
    if not isinstance(v, list) or len(v) != count or not all(isinstance(x, (int, float)) and abs(x) < 1e4 for x in v):
        raise Mistake(f"write {form}, in feet, not {v!r}")
    return v


def read_edits(path, also=()):
    """the tables of an EDITS.toml; also: a key that any of them may have"""
    try:
        doc = tomllib.loads(pathlib.Path(path).read_text())
    except (OSError, ValueError) as e:
        raise Mistake(f"{path}: {e}")
    if odd := set(doc) - {*TABLES, "materials"}:
        raise Mistake(f"{path}: no such table: {', '.join(sorted(odd))}; there are {', '.join(TABLES)} and materials")
    for table, (must, may) in TABLES.items():
        for n, row in enumerate(doc.get(table, []), 1):
            if lack := must - set(row):
                raise Mistake(f"{path}, [[{table}]] {n}: lacks {', '.join(sorted(lack))}")
            if odd := set(row) - must - may - {"why", *also}:
                raise Mistake(f"{path}, [[{table}]] {n}: does not take {', '.join(sorted(odd))}")
    return doc


def change(layers, path, edits, house=None):
    """makes the edits of one file, path, in every layer that they fit; layers: name -> Layer, house: a Description for [[part]]"""
    nowhere = []
    for table in ("drop", "take", "move"):  # what goes first makes room for a new part of the same name
        for n, e in enumerate(edits.get(table, []), 1):
            try:
                did = sum(getattr(of, table)(e) for name, of in layers.items() if e.get("layer", name) == name)
            except Mistake as m:
                raise Mistake(f"{path}, [[{table}]] {n}: {m}")
            if not did:
                nowhere.append(f"[[{table}]] {n}: nothing fits part = {e['part']!r}" + f" with a loose piece in box = {e.get('box')}" * (table == "take"))
    if nowhere:
        raise Mistake(f"{path}: " + "; ".join(nowhere) + ". Nothing was written")
    if edits.get("part") and house is None:
        raise Mistake(f"{path}: [[part]] needs --house, the folder with house.toml")
    from build import MATERIALS
    colors = {**MATERIALS, **(house.doc.get("materials", {}) if house else {}), **edits.get("materials", {})}
    for n, p in enumerate(edits.get("part", []), 1):
        at, material = f"{path}, [[part]] {p['name']}", p.get("material", "wall")
        if material not in colors:
            raise Mistake(f"{at}: no material is called {material}")
        if len(layers) > 1 and p.get("layer") not in layers:
            raise Mistake(f"{at}: layer is one of {', '.join(layers)}")
        try:
            solid = house.solid(p["solid"]) - house.solid(p.get("less", []), "less")
            layers[p.get("layer", next(iter(layers)))].add(p["name"], p["parent"], solid, material, colors[material])
        except Mistake as m:
            raise Mistake(f"{at}: {m}")


def few(names, over):
    """names in one line, without those that are under another of them; over: name -> the names over it"""
    top = [n for n in sorted(names) if not set(over[n]) & set(names)]
    under = {t: sum(t in over[n] for n in names) for t in top}
    return ", ".join(glb.clean(t) + f" (with {under[t]} under it)" * bool(under[t]) for t in top) or "none"


def tell(before, after):
    """prints the parts that are gone, new, and in another file than before; both: file -> name -> the names over it"""
    was, now = ({n: (f, chain) for f, names in side.items() for n, chain in names.items()} for side in (before, after))
    print("gone:", few(was.keys() - now.keys(), {n: c for n, (_, c) in was.items()}))
    print("new:", few(now.keys() - was.keys(), {n: c for n, (_, c) in now.items()}))
    if len(after) > 1:
        # A level or a room is in several files, and stays in those.
        everywhere = lambda side, n: {f for f, names in side.items() if n in names}
        moved = {n: (everywhere(before, n), everywhere(after, n)) for n in was.keys() & now.keys() if not n.startswith(FRAME) and everywhere(before, n) != everywhere(after, n)}
        ways = {}
        for n, (a, b) in moved.items():
            ways.setdefault(f"{' and '.join(sorted(a))} to {' and '.join(sorted(b))}", set()).add(n)
        print("moved between layers:", "; ".join(f"from {way}: {few(names, {n: c for n, (_, c) in now.items()})}" for way, names in sorted(ways.items())) or "none")


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("layer", type=pathlib.Path)
    a.add_argument("edits", type=pathlib.Path)
    a.add_argument("--out", type=pathlib.Path, required=True)
    a.add_argument("--house", type=pathlib.Path)
    a = a.parse_args()
    from describe import Description
    try:
        layer = Layer(a.layer)
        before = {"layer": layer.names()}
        change({"layer": layer}, a.edits, read_edits(a.edits), Description(a.house) if a.house else None)
    except (OSError, ValueError, KeyError, IndexError, struct.error) as e:
        sys.exit(f"{a.layer} cannot be changed: {type(e).__name__} {e}")
    layer.save(a.out)
    print(a.out, len(layer.names()), "nodes", a.out.stat().st_size, "bytes")
    tell(before, {"layer": layer.names()})


if __name__ == "__main__":
    main()
