"""Writes and reads house.glb. The house is in feet, z up; the file is glTF, in meters, y up: X = x, Y = z, Z = -y, times 0.3048."""
import json
import pathlib
import struct

import numpy as np

FOOT = .3048
LINEAR = (np.arange(256) / 255.) ** 2.2  # a byte of a picture -> linear
PICTURE = 4096 * 4096  # pixels of a picture that are kept; a larger one is made smaller, and one above four times this is not opened


class Writer:
    def __init__(self):
        self.nodes, self.meshes, self.materials, self.accessors, self.views, self.data, self.known = [], [], [], [], [], bytearray(), {}

    def material(self, name, rgb, alpha=1.):
        if name not in self.known:
            self.known[name] = len(self.materials)
            self.materials.append(painted(name, rgb, alpha))
        return self.known[name]

    def view(self, data, **more):
        self.data += b"\0" * (-len(self.data) % 4)
        self.views.append(dict(buffer=0, byteOffset=len(self.data), byteLength=len(data), **more))
        self.data += data
        return len(self.views) - 1

    def _accessor(self, values, target, **more):
        self.accessors.append(dict(bufferView=self.view(values.tobytes(), target=target), count=len(values), **more))
        return len(self.accessors) - 1

    def mesh(self, name, points, faces, material):
        p, normal, index = flat(points, faces)
        self.meshes.append(dict(name=name, primitives=[self.primitive(dict(POSITION=p, NORMAL=normal), index, material)]))
        return len(self.meshes) - 1

    def primitive(self, points, index, material=None):
        """points: attribute -> its rows, one for each corner"""
        small, attributes = len(points["POSITION"]) < 65536, {}
        for name, rows in points.items():
            rows = rows.astype("<f4")
            ends = dict(min=rows.min(0).tolist(), max=rows.max(0).tolist()) if name == "POSITION" else {}
            attributes[name] = self._accessor(rows, 34962, componentType=5126, type=f"VEC{rows.shape[1]}", **ends)
        return dict(attributes=attributes, indices=self._accessor(index.astype("<u2" if small else "<u4"), 34963, componentType=5123 if small else 5125, type="SCALAR"), **({} if material is None else dict(material=material)))

    def node(self, name, parent=None, mesh=None, extras=None):
        self.nodes.append(dict(name=name) | ({} if mesh is None else dict(mesh=mesh)) | (dict(extras=extras) if extras else {}))
        if parent is not None:
            self.nodes[parent].setdefault("children", []).append(len(self.nodes) - 1)
        return len(self.nodes) - 1

    def save(self, path, root, extras):
        self.write(path, dict(asset=dict(version="2.0", generator="house-capture model/build.py", extras=extras), scene=0, scenes=[dict(name="house", nodes=[root])]))

    def write(self, path, doc):
        doc = doc | dict(nodes=self.nodes, meshes=self.meshes, materials=self.materials, accessors=self.accessors, bufferViews=self.views, buffers=[dict(byteLength=len(self.data))])
        text = json.dumps(doc, separators=(",", ":")).encode()
        text += b" " * (-len(text) % 4)
        data = bytes(self.data) + b"\0" * (-len(self.data) % 4)
        with open(path, "wb") as f:
            f.write(struct.pack("<III", 0x46546C67, 2, 28 + len(text) + len(data)))
            f.write(struct.pack("<II", len(text), 0x4E4F534A) + text + struct.pack("<II", len(data), 0x004E4942) + data)


def painted(name, rgb, alpha=1.):
    """a material of a display color"""
    m = dict(name=name, doubleSided=False, pbrMetallicRoughness=dict(baseColorFactor=[*(c ** 2.2 for c in rgb), alpha], metallicFactor=0, roughnessFactor=.9))
    return m | (dict(alphaMode="BLEND") if alpha < 1 else {})


def flat(points, faces):
    """a mesh of the house in the file's directions: places, normals, and three corners for each face, which are shared only within a flat one"""
    t = (np.c_[points[:, 0], points[:, 2], -points[:, 1]] * FOOT)[faces]
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    size = np.linalg.norm(n, axis=1)
    t, n = t[size > 1e-12], (n / np.maximum(size, 1e-300)[:, None])[size > 1e-12]
    corners = np.c_[t.reshape(-1, 3), np.repeat(n, 3, 0)].astype("<f4")
    _, first, index = np.unique(np.round(corners.astype(float), 6), axis=0, return_index=True, return_inverse=True)
    return corners[first, :3].copy(), corners[first, 3:].copy(), index.ravel()


def placed(node):
    """the 4 x 4 matrix that a node's own fields say"""
    if "matrix" in node:
        return np.array(node["matrix"], float).reshape(4, 4).T
    m, (x, y, z, w) = np.eye(4), node.get("rotation", (0, 0, 0, 1))
    m[:3, :3] = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)], [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)], [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    m[:3, :3] *= node.get("scale", (1, 1, 1))
    m[:3, 3] = node.get("translation", (0, 0, 0))
    return m


def opened(path):
    """the JSON of a .glb and its data"""
    raw = pathlib.Path(path).read_bytes()
    if raw[:4] != b"glTF":
        raise ValueError(f"{path} is no .glb")
    size = struct.unpack("<I", raw[12:16])[0]
    return json.loads(raw[20:20 + size]), raw[28 + size:]


KINDS = {5126: "<f4", 5125: "<u4", 5123: "<u2", 5122: "<i2", 5121: "u1", 5120: "i1"}
WIDE = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def values(path, doc, data, i):
    """the rows of an accessor. The file may be somebody else's: what it says of itself has to lie inside its data."""
    a = doc["accessors"][i]
    if "bufferView" not in a or "sparse" in a:
        raise ValueError(f"{path}: accessor {i} is packed in a way that glb.py cannot read (Draco, or sparse): save the file without")
    v, kind, wide = doc["bufferViews"][a["bufferView"]], np.dtype(KINDS[a["componentType"]]), WIDE[a["type"]]
    row, count, starts = kind.itemsize * wide, a["count"], (v.get("byteOffset", 0), a.get("byteOffset", 0))
    stride = v.get("byteStride", row)
    if not all(type(n) is int and n >= 0 for n in (count, stride, *starts)) or stride < row or sum(starts) + (stride * (count - 1) + row if count else 0) > len(data):
        raise ValueError(f"{path}: accessor {i} does not lie inside the data of the file: {count} rows of {row} bytes, {stride} apart, from {' + '.join(map(str, starts))}, in {len(data)} bytes")
    out = np.ndarray((count, wide), kind, data, sum(starts), (stride, kind.itemsize))
    return np.maximum(out / np.iinfo(kind).max, -1) if a.get("normalized") else out


def picture(doc, data, texture):
    """the picture of a texture, RGB bytes, or None: where Pillow is not there, as on the server, the file does not hold it, or it is no PNG or JPEG of a sane size.
    The file may be somebody else's."""
    try:
        import io
        from PIL import Image
    except ImportError:
        return None
    try:
        v = doc["bufferViews"][doc["images"][doc["textures"][texture["index"]]["source"]]["bufferView"]]
        at = v.get("byteOffset", 0)
        im = Image.open(io.BytesIO(data[at:at + v["byteLength"]]), formats=["PNG", "JPEG"])
        many = im.width * im.height
        if many > 4 * PICTURE:
            return None
        small = None
        if many > PICTURE:
            small = tuple(max(1, int(n * (PICTURE / many) ** .5)) for n in im.size)
            im.draft("RGB", small)  # a JPEG is then read smaller; others stay as they are
        im = im.convert("RGB")
        if small and im.width * im.height > PICTURE:
            im = im.resize(small)
        return np.asarray(im)
    except (OSError, ValueError, SyntaxError, KeyError, IndexError, Image.DecompressionBombError):
        return None


def texels(image, uv, tint):
    """the linear color of a picture, which repeats, at each u and v, in the color of its material"""
    high, wide = image.shape[:2]
    return LINEAR[image[(uv[..., 1] % 1 * high).astype(int) % high, (uv[..., 0] % 1 * wide).astype(int) % wide]] * tint


def clean(name):
    """a name from a file that may come from anybody, fit to print: control signs and those that turn the writing around become spaces"""
    return "".join(c if c.isprintable() else " " for c in str(name))


def read(path):
    """every mesh of a file, in feet, z up: name, chain (the names of the nodes over it, the house first), tris, normals, rgb, alpha, material, and double: its faces are
    seen from both sides. One with a picture also has image (RGB bytes, one array for all that show it), tint (the color of its material, linear) and uv, a place in it for each corner; its rgb is then the middle of what one sees of it."""
    (doc, data), out, pictures = opened(path), [], {}

    def house(v):
        return np.c_[v[:, 0], -v[:, 2], v[:, 1]]

    def mesh(p, place):
        at = values(path, doc, data, p["attributes"]["POSITION"]) @ place[:3, :3].T + place[:3, 3]
        faces = values(path, doc, data, p["indices"]).reshape(-1, 3).astype(int) if "indices" in p else np.arange(len(at)).reshape(-1, 3)
        if np.linalg.det(place[:3, :3]) < 0:  # a mirror turns the faces round
            faces = faces[:, ::-1]
        tris = house(at)[faces] / FOOT
        if "NORMAL" in p["attributes"]:
            normals = house(values(path, doc, data, p["attributes"]["NORMAL"]) @ np.linalg.inv(place[:3, :3]))[faces]
        else:
            normals = np.repeat(np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])[:, None], 3, 1)
        normals = normals / np.maximum(np.linalg.norm(normals, axis=-1, keepdims=True), 1e-12)
        m = doc["materials"][p["material"]] if "material" in p else {}
        look = m.get("pbrMetallicRoughness", {})
        color, texture, more = look.get("baseColorFactor", [1., 1., 1., 1.]), look.get("baseColorTexture"), {}
        rgb = np.array(color[:3], float)
        corner = f"TEXCOORD_{texture.get('texCoord', 0)}" if texture else ""
        if corner in p["attributes"]:
            try:
                i = doc["textures"][texture["index"]]["source"]  # textures of one picture share it
            except (KeyError, IndexError):
                i = None
            if i not in pictures:
                pictures[i] = picture(doc, data, texture)
            if pictures[i] is not None:
                uv = values(path, doc, data, p["attributes"][corner])[faces].astype(float)
                more = dict(image=pictures[i], tint=rgb, uv=uv)
                rgb = middle(tris, **more)
        return dict(tris=tris, normals=normals, rgb=rgb ** (1 / 2.2), alpha=color[3] if m.get("alphaMode") == "BLEND" else 1., material=clean(m.get("name", "")), double=m.get("doubleSided", False), **more)

    def walk(i, chain, place):
        n = doc["nodes"][i]
        chain, place = [*chain, clean(n.get("name", f"node {i}"))], place @ placed(n)
        for p in doc["meshes"][n["mesh"]]["primitives"] if "mesh" in n else []:
            if p.get("mode", 4) == 4:  # lines and points have no faces
                out.append(dict(name=chain[-1], chain=chain) | mesh(p, place))
        for c in n.get("children", []):
            walk(c, chain, place)
    for r in doc["scenes"][doc.get("scene", 0)]["nodes"]:
        walk(r, [], np.eye(4))
    return out


def middle(tris, image, uv, tint):
    """the mean color of a picture over the faces that show it"""
    size = np.linalg.norm(np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]), axis=1)
    if not size.sum() > 0:
        return LINEAR[image].mean((0, 1)) * tint
    rng = np.random.default_rng(0)
    of, (a, b) = rng.choice(len(tris), 2000, p=size / size.sum()), rng.random((2, 2000, 1))
    a, b = np.where(a + b > 1, 1 - a, a), np.where(a + b > 1, 1 - b, b)
    return texels(image, uv[of, 0] + a * (uv[of, 1] - uv[of, 0]) + b * (uv[of, 2] - uv[of, 0]), tint).mean(0)


def by_name(parts):
    """name -> the part. What has several colors, as a thing of the layer of furniture may, is in the file as several meshes of one node, and is one here"""
    out = {}
    for p in parts:
        out.setdefault(p["name"], []).append(p)
    return {n: v[0] if len(v) == 1 else {**v[0], "tris": np.concatenate([p["tris"] for p in v]), "normals": np.concatenate([p["normals"] for p in v]), "rgb": np.mean([p["rgb"] for p in v], 0)} for n, v in out.items()}
