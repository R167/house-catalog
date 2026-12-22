"""Writes and reads house.glb. The house is in feet, z up; the file is glTF, in meters, y up: X = x, Y = z, Z = -y, times 0.3048."""
import json
import struct

import numpy as np

FOOT = .3048


class Writer:
    def __init__(self):
        self.nodes, self.meshes, self.materials, self.accessors, self.views, self.data, self.known = [], [], [], [], [], bytearray(), {}

    def material(self, name, rgb, alpha=1.):
        if name not in self.known:
            self.known[name] = len(self.materials)
            m = dict(name=name, doubleSided=False, pbrMetallicRoughness=dict(baseColorFactor=[*(c ** 2.2 for c in rgb), alpha], metallicFactor=0, roughnessFactor=.9))
            self.materials.append(m | (dict(alphaMode="BLEND") if alpha < 1 else {}))
        return self.known[name]

    def _accessor(self, values, target, **more):
        self.data += b"\0" * (-len(self.data) % 4)
        self.views.append(dict(buffer=0, byteOffset=len(self.data), byteLength=values.nbytes, target=target))
        self.data += values.tobytes()
        self.accessors.append(dict(bufferView=len(self.views) - 1, count=len(values), **more))
        return len(self.accessors) - 1

    def mesh(self, name, points, faces, material):
        """flat-shaded: corners are shared only within a flat face"""
        t = (np.c_[points[:, 0], points[:, 2], -points[:, 1]] * FOOT)[faces]
        n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        size = np.linalg.norm(n, axis=1)
        t, n = t[size > 1e-12], (n / np.maximum(size, 1e-300)[:, None])[size > 1e-12]
        corners = np.c_[t.reshape(-1, 3), np.repeat(n, 3, 0)].astype("<f4")
        _, first, index = np.unique(np.round(corners.astype(float), 6), axis=0, return_index=True, return_inverse=True)
        p, normal = corners[first, :3].copy(), corners[first, 3:].copy()
        small = len(first) < 65536
        primitive = dict(
            attributes=dict(POSITION=self._accessor(p, 34962, componentType=5126, type="VEC3", min=p.min(0).tolist(), max=p.max(0).tolist()),
                            NORMAL=self._accessor(normal, 34962, componentType=5126, type="VEC3")),
            indices=self._accessor(index.ravel().astype("<u2" if small else "<u4"), 34963, componentType=5123 if small else 5125, type="SCALAR"),
            material=material)
        self.meshes.append(dict(name=name, primitives=[primitive]))
        return len(self.meshes) - 1

    def node(self, name, parent=None, mesh=None, extras=None):
        self.nodes.append(dict(name=name) | ({} if mesh is None else dict(mesh=mesh)) | (dict(extras=extras) if extras else {}))
        if parent is not None:
            self.nodes[parent].setdefault("children", []).append(len(self.nodes) - 1)
        return len(self.nodes) - 1

    def save(self, path, root, extras):
        doc = dict(asset=dict(version="2.0", generator="house-capture model/build.py", extras=extras), scene=0, scenes=[dict(name="house", nodes=[root])], nodes=self.nodes, meshes=self.meshes,
                   materials=self.materials, accessors=self.accessors, bufferViews=self.views, buffers=[dict(byteLength=len(self.data))])
        text = json.dumps(doc, separators=(",", ":")).encode()
        text += b" " * (-len(text) % 4)
        data = bytes(self.data) + b"\0" * (-len(self.data) % 4)
        with open(path, "wb") as f:
            f.write(struct.pack("<III", 0x46546C67, 2, 28 + len(text) + len(data)))
            f.write(struct.pack("<II", len(text), 0x4E4F534A) + text + struct.pack("<II", len(data), 0x004E4942) + data)


def read(path):
    """every mesh of a file, in feet, z up: name, chain (the names of the nodes over it, the house first), tris, normals, rgb, alpha, material"""
    raw = open(path, "rb").read()
    size = struct.unpack("<I", raw[12:16])[0]
    doc, data, out = json.loads(raw[20:20 + size]), raw[28 + size:], []

    def values(i):
        a = doc["accessors"][i]
        v = doc["bufferViews"][a["bufferView"]]
        wide = {"VEC3": 3, "SCALAR": 1}[a["type"]]
        return np.frombuffer(data, {5126: "<f4", 5125: "<u4", 5123: "<u2"}[a["componentType"]], a["count"] * wide, v.get("byteOffset", 0) + a.get("byteOffset", 0)).reshape(-1, wide)

    def house(v):
        return np.c_[v[:, 0], -v[:, 2], v[:, 1]].astype(float)

    def walk(i, chain):
        n = doc["nodes"][i]
        chain = [*chain, n["name"]]
        for p in doc["meshes"][n["mesh"]]["primitives"] if "mesh" in n else []:
            faces = values(p["indices"]).reshape(-1, 3).astype(int)
            m = doc["materials"][p["material"]]
            color = m["pbrMetallicRoughness"]["baseColorFactor"]
            out.append(dict(name=n["name"], chain=chain, tris=house(values(p["attributes"]["POSITION"]))[faces] / FOOT, normals=house(values(p["attributes"]["NORMAL"]))[faces],
                            rgb=np.array(color[:3]) ** (1 / 2.2), alpha=color[3], material=m["name"]))
        for c in n.get("children", []):
            walk(c, chain)
    for r in doc["scenes"][0]["nodes"]:
        walk(r, [])
    return out
