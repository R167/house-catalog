"""Closed solids from plans: regions are shapely polygons in feet, solids are manifold3d ones."""
import manifold3d as m3
import numpy as np
import shapely
from shapely.geometry import LineString, Polygon, box

EMPTY = m3.Manifold()


def polygons(region):
    parts = getattr(region, "geoms", [region])
    return [p for p in parts if isinstance(p, Polygon) and p.area > 1e-4]


def grow(region, by):
    return region.buffer(by, join_style="mitre")


def ring(region, deep):
    """the strip along the inside of a region's edge"""
    return region.difference(grow(region, -deep))


def rings_of(polygon):
    polygon = shapely.geometry.polygon.orient(polygon)
    return [np.array(r.coords)[:-1] for r in [polygon.exterior, *polygon.interiors]]


def from_mesh(points, faces):
    """a solid from a closed mesh, whichever way round its faces go"""
    points, faces = np.asarray(points, float), np.asarray(faces)
    a, b, c = (points[faces[:, i]] for i in range(3))
    if np.einsum("ij,ij->i", a, np.cross(b, c)).sum() < 0:
        faces = faces[:, ::-1]
    m = m3.Manifold(m3.Mesh64(points, faces.astype(np.uint64)))
    if m.status() != m3.Error.NoError:
        raise ValueError(f"not a closed solid: {m.status()}")
    return m


def to_mesh(solid):
    m = solid.to_mesh64()
    return np.array(m.vert_properties)[:, :3], np.array(m.tri_verts).astype(int)


def sweep(rings, at0, at1):
    """a solid between two copies of a flat outline; at0 and at1 turn its points into points in the house"""
    flat = np.vstack(rings)
    top = np.array(m3.triangulate(rings))
    n = len(flat)
    faces, start = [top[:, ::-1], top + n], 0
    for r in rings:
        i = start + np.arange(len(r))
        j = start + (np.arange(len(r)) + 1) % len(r)
        faces += [np.c_[i, j, j + n], np.c_[i, j + n, i + n]]
        start += len(r)
    return from_mesh(np.vstack([at0(flat), at1(flat)]), np.vstack(faces))


def prism(region, z0, z1):
    """a region between two heights; each is a number or a function of x and y (a flat slope)"""
    def lift(z):
        return lambda p: np.c_[p, [z(*q) for q in p] if callable(z) else np.full(len(p), float(z))]
    flat = not callable(z0) and not callable(z1)
    parts = [p.simplify(1e-4) if flat else p for p in polygons(region)]
    return union(sweep(rings_of(p), lift(z0), lift(z1)) for p in parts)


def across(axis, outline, a, b):
    """an outline of (y, height) swept along x from a to b, or of (x, height) along y"""
    def put(v):
        return lambda p: np.insert(p, 0 if axis == "x" else 1, v, axis=1)
    return union(sweep(rings_of(p), put(a), put(b)) for p in polygons(Polygon(outline).buffer(0)))


def block(x0, x1, y0, y1, z0, z1):
    return prism(box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), z0, z1)


def bar(p, q, wide, z0, z1):
    return prism(LineString([p, q]).buffer(wide / 2, cap_style="flat"), z0, z1)


def beyond(p, q, shift=0.):
    """everything to the right of the line from p to q, moved that far to the right"""
    p, q = np.array(p), np.array(q)
    d = (q - p) / np.linalg.norm(q - p)
    right = np.array([d[1], -d[0]])
    p, q = p + right * shift, q + right * shift
    return Polygon([p - d * 99, p + d * 99, p + d * 99 + right * 99, p - d * 99 + right * 99])


def plate(p, d, side, outline, t0, t1):
    """a board that stands on a wall: outline is (feet along d from p, height), and it is t0 to t1 thick to the side"""
    def put(t):
        return lambda v: np.c_[p + np.outer(v[:, 0], d) + side * t, v[:, 1]]
    return union(sweep(rings_of(g), put(t0), put(t1)) for g in polygons(Polygon(outline).buffer(0)))


def hull(points):
    return m3.Manifold.hull_points(np.array(points, float))


def union(solids):
    solids = list(solids)
    return m3.Manifold.batch_boolean(solids, m3.OpType.Add) if solids else EMPTY


def below(solid, planes, down=0.):
    """what of a solid is under every plane z = a + bx*x + by*y, each lowered by down"""
    for a, bx, by in planes:
        n = np.array([bx, by, -1.])
        size = np.linalg.norm(n)
        solid = solid.trim_by_plane(tuple(n / size), float((down - a) / size))
    return solid


def edging(region, z, high, out):
    """a slanted strip around the inside of a region, its top at z: crown molding"""
    p = rings_of(region.simplify(.001))[0]
    n = len(p)
    along = np.roll(p, -1, 0) - p
    along /= np.linalg.norm(along, axis=1)[:, None]
    inward = np.c_[-along[:, 1], along[:, 0]]
    before = np.roll(inward, 1, 0)
    inner = p + (inward + before) / (1 + (inward * before).sum(1))[:, None] * out
    points = np.r_[np.c_[p, np.full(n, z - high)], np.c_[p, np.full(n, z)], np.c_[inner, np.full(n, z)]]
    i = np.arange(n)
    j = (i + 1) % n
    faces = [f for a, b in ((2, 0), (1, 2), (0, 1)) for f in (np.c_[a * n + i, a * n + j, b * n + j], np.c_[a * n + i, b * n + j, b * n + i])]
    return from_mesh(points, np.vstack(faces))


def terrain(points, bottom):
    """ground through points of (x, y, height), flat between each three that lie next to each other, down to one height"""
    points = np.array(points, float)
    cells = shapely.delaunay_triangles(shapely.MultiPoint(points[:, :2])).geoms
    index = {tuple(p): k for k, p in enumerate(points[:, :2])}
    up = np.array([[index[c] for c in shapely.geometry.polygon.orient(t).exterior.coords[:3]] for t in cells if t.area > 1e-9])
    sides = {(a, b) for t in up for a, b in zip(t, np.roll(t, -1))}
    n = len(points)
    faces = [up, up[:, ::-1] + n]
    for a, b in sides:
        if (b, a) not in sides:  # on the outside
            faces.append(np.array([(a, a + n, b + n), (a, b + n, b)]))
    under = points.copy()
    under[:, 2] = bottom
    return from_mesh(np.vstack([points, under]), np.vstack(faces))


def sheet(x, y, z, thick=None, bottom=None):
    """ground or paving over a grid: z[row of y][column of x], as thick as said (upward when that is negative: a ceiling) or down to one height"""
    x, y, z = np.array(x, float), np.array(y, float), np.array(z, float)
    if z.shape != (len(y), len(x)):
        raise ValueError(f"a sheet of {len(x)} x and {len(y)} y has {z.shape} heights")
    nx, ny = len(x), len(y)
    top = np.array([(x[a], y[b], z[b, a]) for b in range(ny) for a in range(nx)])
    under = top.copy()
    under[:, 2] = under[:, 2] - thick if bottom is None else bottom
    if bottom is None and thick < 0:
        top, under = under, top
    n, faces = len(top), []
    for b in range(ny - 1):
        for a in range(nx - 1):
            p, q, r, s = b * nx + a, b * nx + a + 1, (b + 1) * nx + a + 1, (b + 1) * nx + a
            faces += [(p, q, r), (p, r, s), (p + n, r + n, q + n), (p + n, s + n, r + n)]
    edge = [*range(nx - 1), *(b * nx + nx - 1 for b in range(ny - 1)), *((ny - 1) * nx + a for a in range(nx - 1, 0, -1)), *(b * nx for b in range(ny - 1, 0, -1))]
    for p, q in zip(edge, edge[1:] + edge[:1]):
        faces += [(p, q + n, q), (p, p + n, q + n)]
    return from_mesh(np.vstack([top, under]), np.array(faces))
