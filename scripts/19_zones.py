"""19 — Hand-described zones (user notes) -> 3D scene objects.

Reads data/annotations/overrides/zones/*.json (one per zone; shapes/colours from the user's photo descriptions,
positions from the note polygon + DBGT features) and writes:
  outputs/map/zones.glb           one node per zone object (monument, fence, wall, benches, trees, lamp, paving)
  outputs/map/zones_collision.json extra walk-mode obstacles (fence, wall, monument base, benches)
  outputs/map/zones_mask.json     zone polygons in scene coords: the viewer hides generic trees/props inside them

Currently: "Alberetti" (war memorial garden on Piazza Maggiore, images/alberetti.png). Interpretation, not survey.
"""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, trimesh
from shapely.geometry import Polygon, Point, LineString, box as sbox
from shapely import affinity
import terrain_sampler as TS

ZDIR = ROOT / "data" / "annotations" / "overrides" / "zones"
MAP = OUTPUTS / "map"
O = json.loads((OUTPUTS / "origin.json").read_text())
OX, OY, OZ = O["origin_x"], O["origin_y"], O["origin_z"]
RNG = np.random.default_rng(19)
Y_UP = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], float)


def rgb(h): h = h.lstrip("#"); return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


FLAT = []   # (polygon EPSG:25833, level m a.s.l.) of zones that are flat platforms


def gz(e, n):
    for poly, lvl in FLAT:
        if poly.contains(Point(e, n)): return lvl
    return float(TS.sample(OUTPUTS, [e], [n])[0])


def gz_terrain(e, n): return float(TS.sample(OUTPUTS, [e], [n])[0])


def col(m, c):
    m.visual = trimesh.visual.ColorVisuals(m, face_colors=np.tile(np.r_[c, 255], (len(m.faces), 1)).astype(np.uint8)); return m


def at(m, e, n, z, yaw=0.0):
    m.apply_transform(trimesh.transformations.rotation_matrix(yaw, (0, 0, 1)))
    m.apply_translation((e - OX, n - OY, z - OZ)); return m


def bx(sx, sy, sz, z0=0.0): m = trimesh.creation.box((sx, sy, sz)); m.apply_translation((0, 0, z0 + sz / 2)); return m


def cyl(r, h, z0=0.0, sec=12, r2=None):
    if r2 is None: m = trimesh.creation.cylinder(r, h, sections=sec)
    else: m = trimesh.creation.cone(r, h, sections=sec) if r2 == 0 else frustum(r, r2, h, sec)
    m.apply_translation((0, 0, z0 + (h / 2 if r2 is None else 0))); return m


def frustum(r1, r2, h, sec):
    a = np.linspace(0, 2 * np.pi, sec, endpoint=False)
    V = np.r_[np.c_[r1 * np.cos(a), r1 * np.sin(a), np.zeros(sec)], np.c_[r2 * np.cos(a), r2 * np.sin(a), np.full(sec, h)], [[0, 0, 0], [0, 0, h]]]
    F = []
    for i in range(sec):
        j = (i + 1) % sec; F += [(i, j, sec + j), (i, sec + j, sec + i), (2 * sec, j, i), (2 * sec + 1, sec + i, sec + j)]
    return trimesh.Trimesh(V, F, process=True)


def ext(poly, h, z0=0.0):
    m = trimesh.creation.extrude_polygon(poly, h); m.apply_translation((0, 0, z0)); return m


def blob(r, h, sec=10):
    m = trimesh.creation.icosphere(2, 1.0); m.apply_scale((r, r, h / 2)); m.apply_translation((0, 0, h / 2))
    v = m.vertices; v[:, :2] *= 1 + 0.12 * np.sin(3 * np.arctan2(v[:, 1], v[:, 0]) + RNG.uniform(0, 6))[:, None]; return m


# ------------------------------------------------------------------------------------------------- objects
def monument(C, h_total=7.8):
    """White-stone war memorial: stepped platform, carved pedestal, tall pillar with inscription panel, crown, statue."""
    P = []
    s, s2, pd, st = rgb(C["stone"]), rgb(C["stone2"]), rgb(C["pedestal"]), rgb(C["statue"])
    P += [col(bx(3.4, 3.4, 0.3), s2), col(bx(2.9, 2.9, 0.3, 0.3), pd), col(bx(2.4, 2.4, 0.25, 0.6), s2)]
    P += [col(bx(1.9, 1.9, 1.5, 0.85), pd), col(bx(2.1, 2.1, 0.2, 2.35), s)]                 # carved pedestal + cornice
    for ang in range(4):                                                                       # relief panels on 4 faces
        m = col(bx(1.1, 0.06, 0.9, 1.15), s2); m.apply_translation((0, -0.98, 0)); m.apply_transform(trimesh.transformations.rotation_matrix(ang * np.pi / 2, (0, 0, 1))); P.append(m)
    P += [col(bx(1.2, 1.2, 0.35, 2.55), pd), col(bx(0.95, 0.95, 3.0, 2.9), s)]                 # pillar
    for ang in range(4):                                                                       # inscription (engraved lines)
        for k in range(5):
            m = col(bx(0.6, 0.03, 0.05, 3.5 + k * 0.28), (120, 116, 106)); m.apply_translation((0, -0.49, 0))
            m.apply_transform(trimesh.transformations.rotation_matrix(ang * np.pi / 2, (0, 0, 1))); P.append(m)
        for sx in (-0.5, 0.5):
            m = col(bx(0.08, 0.08, 3.0, 2.9), s2); m.apply_translation((sx, -0.5, 0)); m.apply_transform(trimesh.transformations.rotation_matrix(ang * np.pi / 2, (0, 0, 1))); P.append(m)
    P += [col(bx(1.25, 1.25, 0.25, 5.9), s2), col(frustum(0.62, 0.8, 0.45, 16).apply_translation((0, 0, 6.15)), pd)]   # crown
    for ang in range(4):                                                                       # garland swags
        m = col(trimesh.creation.torus(0.32, 0.06, 16, 6), s2); m.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, (1, 0, 0)))
        m.apply_translation((0, -0.52, 5.65)); m.apply_transform(trimesh.transformations.rotation_matrix(ang * np.pi / 2, (0, 0, 1))); P.append(m)
    P.append(col(bx(0.7, 0.7, 0.18, 6.6), s))
    # standing robed figure with raised arm (simple sculpture), faces -y (rotated to the piazza by the caller)
    zb = 6.78
    P.append(col(frustum(0.3, 0.17, 1.05, 14).apply_translation((0, 0, zb)), st))                # robe
    P.append(col(frustum(0.17, 0.14, 0.4, 12).apply_translation((0, 0, zb + 1.05)), st))         # torso
    hd = trimesh.creation.icosphere(2, 0.12); hd.apply_translation((0, 0, zb + 1.57)); P.append(col(hd, st))
    arm = cyl(0.045, 0.6); arm.apply_transform(trimesh.transformations.rotation_matrix(np.radians(-25), (1, 0, 0))); arm.apply_translation((0.17, -0.1, zb + 1.55)); P.append(col(arm, st))
    arm2 = cyl(0.045, 0.45); arm2.apply_transform(trimesh.transformations.rotation_matrix(np.radians(30), (0, 1, 0))); arm2.apply_translation((-0.2, 0, zb + 1.2)); P.append(col(arm2, st))
    wr = trimesh.creation.torus(0.09, 0.025, 10, 6); wr.apply_translation((0.2, -0.24, zb + 1.85)); P.append(col(wr, (190, 180, 150)))   # wreath
    return P


def iron_fence(line, C, h=1.0, gate_at=None, post=1.8):
    """Wrought-iron railing on a low stone border: posts, rails, bars, scroll rings; optional gate with pointed arch."""
    P = []; iron, border = rgb(C["iron"]), rgb(C["border"])
    L = line.length
    for i in range(len(line.coords) - 1):
        a, b = np.array(line.coords[i]), np.array(line.coords[i + 1]); l = np.hypot(*(b - a)); ang = np.arctan2(*(b - a)[::-1]); m = (a + b) / 2
        P.append(at(col(bx(l + 0.25, 0.3, 0.3), border), m[0], m[1], gz(*m) - 0.05, ang))
        for zz in (0.35, h - 0.05): P.append(at(col(bx(l, 0.04, 0.04, zz), iron), m[0], m[1], gz(*m) - 0.05, ang))
    for d in np.arange(0, L + 1e-6, 0.13):
        p = np.array(line.interpolate(d).coords[0]); z = gz(*p) - 0.05
        if gate_at is not None and abs(d - gate_at) < 0.8: continue
        P.append(at(col(cyl(0.012, h - 0.3, 0.3, 5), iron), p[0], p[1], z))
    for d in np.arange(0.4, L, 0.65):
        if gate_at is not None and abs(d - gate_at) < 1.0: continue
        p = np.array(line.interpolate(d).coords[0]); q = np.array(line.interpolate(min(d + 0.05, L)).coords[0]); ang = np.arctan2(*(q - p)[::-1])
        r = col(trimesh.creation.torus(0.15, 0.012, 14, 4), iron); r.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, (1, 0, 0)))
        r.apply_translation((0, 0, 0.67)); P.append(at(r, p[0], p[1], gz(*p) - 0.05, ang))
    for d in np.arange(0, L + 1e-6, post):
        p = np.array(line.interpolate(min(d, L)).coords[0]); z = gz(*p) - 0.05
        P += [at(col(bx(0.28, 0.28, h + 0.1), border), p[0], p[1], z), at(col(trimesh.creation.icosphere(1, 0.13).apply_translation((0, 0, h + 0.22)), border), p[0], p[1], z)]
    if gate_at is not None:
        p = np.array(line.interpolate(gate_at).coords[0]); q = np.array(line.interpolate(min(gate_at + 0.05, L)).coords[0]); ang = np.arctan2(*(q - p)[::-1]); z = gz(*p) - 0.05
        for sx in (-0.8, 0.8): P.append(at(col(bx(0.3, 0.3, h + 0.6).apply_translation((sx, 0, 0)), border), p[0], p[1], z, ang))
        lancet = Point(0, 0).buffer(0.62, resolution=12).intersection(Point(0.6, 0).buffer(1.2)).intersection(Point(-0.6, 0).buffer(1.2))
        frame = sbox(-0.65, 0.3, 0.65, h).union(affinity.translate(affinity.scale(lancet, 1, 1.2), 0, h))
        ring = frame.exterior.buffer(0.03)
        for g in getattr(ring, "geoms", [ring]):
            m = ext(g, 0.04); m.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, (1, 0, 0))); P.append(at(col(m, iron), p[0], p[1], z, ang))
        for x in np.arange(-0.55, 0.56, 0.11):
            m = col(bx(0.02, 0.02, h - 0.3, 0.3), iron); m.apply_translation((x, 0, 0)); P.append(at(m, p[0], p[1], z, ang))
    return P


def stone_wall_railing(line, C, h_wall=0.6, h_rail=0.9, level=None):
    P = []; wall, iron = rgb(C["wall"]), rgb(C["iron"]); L = line.length
    if level is not None:
        gz = lambda e, n: level
    for i in range(len(line.coords) - 1):
        a, b = np.array(line.coords[i]), np.array(line.coords[i + 1]); l = np.hypot(*(b - a)); ang = np.arctan2(*(b - a)[::-1])
        n = max(1, int(l / 1.0))
        for k in range(n):                                       # follow the terrain in 1 m steps
            t0, t1 = k / n, (k + 1) / n; m = a + (b - a) * (t0 + t1) / 2; z = gz(*m)
            P.append(at(col(bx(l / n + 0.02, 0.45, h_wall + 0.6), wall), m[0], m[1], z - 0.6, ang))   # parapet
            P.append(at(col(bx(l / n + 0.02, 0.55, 0.08, h_wall), rgb(C["border"])), m[0], m[1], z, ang))
            P.append(at(col(bx(l / n, 0.04, 0.04, h_wall + h_rail - 0.04), iron), m[0], m[1], z, ang))
            P.append(at(col(bx(l / n, 0.03, 0.03, h_wall + 0.12), iron), m[0], m[1], z, ang))
    for d in np.arange(0, L, 0.14):
        p = np.array(line.interpolate(d).coords[0]); P.append(at(col(cyl(0.011, h_rail - 0.08, h_wall + 0.08, 5), iron), p[0], p[1], gz(*p)))
    for d in np.arange(0, L + 0.01, 2.0):
        p = np.array(line.interpolate(min(d, L)).coords[0]); P.append(at(col(bx(0.06, 0.06, h_rail + 0.05, h_wall), iron), p[0], p[1], gz(*p)))
    for d in np.arange(1.2, L - 1, 4.5):                           # terracotta planters on the wall (as in the photo)
        p = np.array(line.interpolate(d).coords[0]); q = np.array(line.interpolate(d + 0.1).coords[0]); ang = np.arctan2(*(q - p)[::-1]); z = gz(*p) + h_wall + 0.08
        P += [at(col(bx(0.9, 0.35, 0.3), rgb(C["planter"])), p[0], p[1], z, ang), at(col(blob(0.45, 0.45).apply_scale((1, 0.45, 1)).apply_translation((0, 0, 0.25)), rgb(C["shrub"])), p[0], p[1], z, ang)]
    return P


def bench(C):
    c = rgb(C["bench"]); P = []
    for k in range(4): P.append(col(bx(1.8, 0.09, 0.03, 0.44).apply_translation((0, -0.2 + k * 0.11, 0)), c))
    for k in range(3):
        m = col(bx(1.8, 0.03, 0.08, 0.6 + k * 0.12), c); m.apply_translation((0, 0.2, 0)); P.append(m)
    for sx in (-0.78, 0.78):
        P += [col(bx(0.05, 0.5, 0.05, 0.42).apply_translation((sx, 0, 0)), c), col(bx(0.05, 0.05, 0.44).apply_translation((sx, -0.2, 0)), c),
              col(bx(0.05, 0.05, 0.95).apply_translation((sx, 0.22, 0)), c), col(bx(0.05, 0.42, 0.04, 0.66).apply_translation((sx, -0.02, 0)), c)]
    return P


def tree(C, h, r):
    trunk = col(cyl(0.16 * h / 7, h * 0.45, 0, 8), rgb(C["trunk"]))
    P = [trunk]
    for k in range(4):
        cc = rgb(C["canopy"] if k % 2 else C["canopy2"]); d = RNG.uniform(0, r * 0.35, 2) * RNG.choice([-1, 1], 2)
        m = blob(r * RNG.uniform(0.7, 0.95), h * 0.55 * RNG.uniform(0.8, 1.0)); m.apply_translation((d[0], d[1], h * 0.38 + RNG.uniform(0, h * 0.08))); P.append(col(m, cc))
    return P


def lamp(C, h=4.2):
    c = rgb(C["lamp"]); P = []
    P += [col(cyl(0.3, 0.2, 0, 16), c), col(frustum(0.26, 0.16, 0.5, 16).apply_translation((0, 0, 0.2)), c)]
    P += [col(trimesh.creation.icosphere(2, 0.2).apply_translation((0, 0, 0.85)), c), col(frustum(0.13, 0.07, h - 1.0, 12).apply_translation((0, 0, 0.95)), c)]
    for z in (1.4, 2.4, h - 0.2): P.append(col(cyl(0.1, 0.06, z, 12), c))
    P += [col(frustum(0.12, 0.22, 0.12, 8).apply_translation((0, 0, h)), c), col(frustum(0.2, 0.26, 0.5, 8).apply_translation((0, 0, h + 0.1)), (245, 236, 200)),
          col(frustum(0.3, 0.05, 0.25, 8).apply_translation((0, 0, h + 0.6)), c)]
    return P


def paving(poly_scene, C, z_of):
    """Cobblestone texture-free paving: mosaic of small slightly offset stone tiles inside the zone (scene coords)."""
    P = []; cols = [rgb(c) for c in C["paving"]]
    x0, y0, x1, y1 = poly_scene.bounds; s = 0.5
    V, F, FC = [], [], []
    for x in np.arange(x0, x1, s):
        for y in np.arange(y0, y1, s):
            c = Point(x + s / 2, y + s / 2)
            if not poly_scene.contains(c): continue
            z = z_of(x + s / 2, y + s / 2) + 0.04 + RNG.uniform(0, 0.015); g = 0.04
            k = len(V); V += [(x + g, y + g, z), (x + s - g, y + g, z), (x + s - g, y + s - g, z), (x + g, y + s - g, z)]
            F += [(k, k + 1, k + 2), (k, k + 2, k + 3)]; cc = cols[RNG.integers(len(cols))]; FC += [cc, cc]
            k = len(V); V += [(x, y, z - 0.03), (x + s, y, z - 0.03), (x + s, y + s, z - 0.03), (x, y + s, z - 0.03)]
            F += [(k, k + 1, k + 2), (k, k + 2, k + 3)]; FC += [(70, 66, 58)] * 2
    m = trimesh.Trimesh(np.array(V), np.array(F), process=False)
    m.visual = trimesh.visual.ColorVisuals(m, face_colors=np.c_[np.array(FC), np.full(len(FC), 255)].astype(np.uint8))
    return [m]


# ------------------------------------------------------------------------------------------------- zone
def build_alberetti(Z):
    C = Z["colors"]; zone = Polygon(Z["zone"]); out = {}; coll = []
    if "flat" in Z:
        if Z["flat"]["level"] == "auto":       # piazza level = median ground just outside the edges that do not drop away
            r = np.asarray(zone.exterior.coords); s = []
            for i in range(len(r) - 1):
                a, b = r[i], r[i + 1]; L = np.hypot(*(b - a)); n = np.array([b[1] - a[1], -(b[0] - a[0])]) / L
                if zone.contains(Point((a + b) / 2 + n)): n = -n
                s += [gz_terrain(*(a + (b - a) * t + n * 1.5)) for t in np.linspace(0, 1, max(2, int(L) + 1))]
            s = np.array(s); hi = s[s > np.percentile(s, 40)]
            Z["flat"]["level"] = round(float(np.median(hi)), 2)
        FLAT.append((zone.buffer(0.05), Z["flat"]["level"])); print("  flat platform level", Z["flat"]["level"], "m a.s.l.")
    me, mn = Z["monument"]["en"]; mz = gz(me, mn)
    fa = np.array(Z["monument"]["face_toward"]) - [me, mn]; yaw = np.arctan2(fa[1], fa[0]) + np.pi / 2   # statue faces the piazza
    out["monumento"] = [at(m, me, mn, mz - 0.1, yaw) for m in monument(C)]
    coll.append({"poly": affinity.rotate(sbox(me - 1.7, mn - 1.7, me + 1.7, mn + 1.7), np.degrees(yaw), origin=(me, mn))})
    # square enclosure aligned with the monument, gate toward the piazza
    half = Z["enclosure_m"] / 2
    sq = affinity.rotate(sbox(me - half, mn - half, me + half, mn + half), np.degrees(yaw), origin=(me, mn))
    ring = np.asarray(sq.exterior.coords)
    k0 = int(np.argmin([np.hypot(*((ring[i] + ring[i + 1]) / 2 - Z["monument"]["face_toward"])) for i in range(4)]))
    ring = np.r_[ring[k0:-1], ring[:k0], ring[k0:k0 + 1]]
    fence = LineString(ring)
    out["recinzione"] = iron_fence(fence, C, gate_at=Z["enclosure_m"] / 2)
    coll.append({"line": fence, "h": 0.12, "gap": (Z["enclosure_m"] / 2, 0.75)})
    # garden inside the enclosure: shrubs + groundcover
    inner = sq.buffer(-0.35); gp = []
    base_sq = affinity.rotate(sbox(me - 1.75, mn - 1.75, me + 1.75, mn + 1.75), np.degrees(yaw), origin=(me, mn))
    gc = trimesh.creation.extrude_polygon(affinity.translate(inner.difference(base_sq), -OX, -OY), 0.08)
    gc.apply_translation((0, 0, mz - OZ - 0.02)); gp.append(col(gc, rgb(C["shrub"])))
    for k, (dx, dy) in enumerate([(-1, -1), (1, -1), (1, 1), (-1, 1)]):
        p = np.array([me, mn]) + np.array([[np.cos(yaw), -np.sin(yaw)], [np.sin(yaw), np.cos(yaw)]]) @ np.array([dx, dy]) * (half - 0.6)
        gp.append(at(col(blob(0.45, 0.7), rgb(C["shrub"])), p[0], p[1], mz))
    out["giardino_monumento"] = gp
    # trees and benches arranged around the monument square
    tr, bn = [], []
    for k in range(Z["trees"]):
        a = yaw + np.pi / 4 + k * 2 * np.pi / Z["trees"]; p = np.array([me, mn]) + Z["tree_ring_m"] * np.array([np.cos(a), np.sin(a)])
        p = np.array(zone.buffer(-1.2).exterior.interpolate(zone.buffer(-1.2).exterior.project(Point(p))).coords[0]) if not zone.buffer(-1.2).contains(Point(p)) else p
        h = RNG.uniform(6.5, 9.0) if k % 3 else RNG.uniform(9, 11); tr += [at(m, p[0], p[1], gz(*p) - 0.1) for m in tree(C, h, h * 0.42)]
    out["alberi"] = tr
    for k in range(Z["benches"]):
        a = yaw + k * np.pi / 2; d = np.array([np.cos(a), np.sin(a)]); p = np.array([me, mn]) + d * Z["bench_ring_m"]
        if not zone.contains(Point(p)): continue
        bn += [at(m, p[0], p[1], gz(*p), a - np.pi / 2) for m in bench(C)]
        coll.append({"poly": affinity.rotate(sbox(p[0] - 0.95, p[1] - 0.3, p[0] + 0.95, p[1] + 0.3), np.degrees(a - np.pi / 2), origin=tuple(p))})
    out["panchine"] = bn
    # flat platform at piazza level: a stone-faced block whose sides are the vertical drop (strapiombo)
    lvl = Z["flat"]["level"]
    ring_z = np.asarray(zone.exterior.coords)
    tmin = min(gz_terrain(*p) for p in ring_z) - 1.0
    plat = trimesh.creation.extrude_polygon(affinity.translate(zone, -OX, -OY), lvl - tmin); plat.apply_translation((0, 0, tmin - OZ))
    out["piattaforma"] = [col(plat, rgb(C["wall"]))]
    # parapet + iron railing on the green-area edge and wherever the outside ground drops more than cliff_min_drop
    lines = []
    for i in range(len(ring_z) - 1):
        a, b = ring_z[i], ring_z[i + 1]; L = np.hypot(*(b - a)); n = np.array([b[1] - a[1], -(b[0] - a[0])]) / L
        if zone.contains(Point((a + b) / 2 + n)): n = -n
        ts = np.linspace(0, 1, max(2, int(L) + 1)); drop = np.array([lvl - gz_terrain(*(a + (b - a) * t + n * 1.5)) for t in ts])
        on = (drop > Z["flat"]["cliff_min_drop"]) | (i == Z["wall_edge"])
        k = 0
        while k < len(ts):
            if not on[k]: k += 1; continue
            j = k
            while j + 1 < len(ts) and on[j + 1]: j += 1
            if j > k: lines.append(LineString([a + (b - a) * ts[k], a + (b - a) * ts[j]]))
            k = j + 1
    from shapely.ops import linemerge
    merged = linemerge(lines) if lines else None
    wl_all = list(getattr(merged, "geoms", [merged])) if merged is not None else []
    out["muretto_ringhiera"] = [m for wl in wl_all for m in stone_wall_railing(wl, C, level=lvl)]
    for wl in wl_all: coll.append({"line": wl, "h": 0.3})
    Z["_railing_m"] = round(sum(w.length for w in wl_all), 1)
    # historic cast-iron lamp at the piazza side of the enclosure
    lp = np.array(sq.exterior.coords[k0]) + (np.array(Z["monument"]["face_toward"]) - [me, mn]) / np.hypot(*fa) * 1.6
    out["lampione"] = [at(m, lp[0], lp[1], gz(*lp)) for m in lamp(C)]
    # cobblestone paving over the whole zone
    zs = affinity.translate(zone, -OX, -OY)
    out["pavimentazione"] = paving(zs, C, lambda x, y: gz(x + OX, y + OY) - OZ)
    return out, coll, zone


def main():
    scene = trimesh.Scene(); coll_all = {"polys": [], "walls": []}; masks = []
    for f in sorted(ZDIR.glob("*.json")):
        Z = json.loads(f.read_text())
        builder = {"Alberetti": build_alberetti}.get(Z["name"])
        if builder is None: print("no builder for zone", Z["name"]); continue
        parts, coll, zone = builder(Z)
        for name, ms in parts.items():
            ms = [m for m in ms if len(m.faces)]
            if not ms: continue
            m = trimesh.util.concatenate(ms); m.apply_transform(Y_UP)
            scene.add_geometry(m, node_name=f"{Z['name']}__{name}", geom_name=f"{Z['name']}__{name}")
            print(f"  {Z['name']}/{name}: {len(m.faces)} faces")
        sc = lambda xy: [round(xy[0] - OX, 2), round(-(xy[1] - OY), 2)]
        for c in coll:
            if "poly" in c: coll_all["polys"].append([v for p in c["poly"].exterior.coords for v in sc(p)])
            else:
                line = c["line"]
                if "gap" in c:
                    g0, gw = c["gap"]; pieces = [(0, g0 - gw), (g0 + gw, line.length)]
                else: pieces = [(0, line.length)]
                for a, b in pieces:
                    pts = [line.interpolate(d) for d in np.linspace(a, b, max(2, int((b - a) / 0.5) + 1))]
                    coll_all["walls"].append({"h": c["h"], "c": [v for p in pts for v in sc((p.x, p.y))]})
        mk = {"name": Z["name"], "poly": [v for p in zone.exterior.coords for v in sc(p)], "hide": ["trees", "props"]}
        if "flat" in Z: mk["flat_y"] = round(Z["flat"]["level"] - OZ, 3)
        masks.append(mk)
        if "_railing_m" in Z: print("  railing/parapet length", Z["_railing_m"], "m")
    scene.export(MAP / "zones.glb", include_normals=True)
    (MAP / "zones_collision.json").write_text(json.dumps(coll_all))
    (MAP / "zones_mask.json").write_text(json.dumps(masks))
    print("zones.glb", round((MAP / "zones.glb").stat().st_size / 1e6, 2), "MB;", len(coll_all["polys"]), "obstacles,", len(coll_all["walls"]), "walls")


if __name__ == "__main__":
    main()
