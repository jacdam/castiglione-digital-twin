"""Hand-modelled landmarks of Piazza Maggiore (used by 18_architecture.py).

Position, footprint, orientation and heights come from DBGT 2020 (EPSG:25833) and from the facade lines that look onto
Piazza Maggiore (OSM pin "Castiglione in Teverina"). Shape, openings, decoration and colours come from the structured
descriptions the user produced from his photos (ChatGPT JSON, kept in data/annotations/overrides/landmarks/).
Everything here is an interpretation of those descriptions: proportions are adapted to the measured DBGT widths/heights.

Local facade frame: u = metres along the facade from the viewer's left, v = metres above the facade ground,
w = metres outwards from the wall plane (negative = inside the building).
"""
import importlib
import numpy as np, trimesh
from shapely.geometry import Polygon, Point, LineString, box as sbox
from shapely.ops import unary_union
from shapely import affinity
from shapely.geometry.polygon import orient

M07 = importlib.import_module("07_mesh")
PIAZZA = np.array([270778.9, 4725181.4])          # OSM "Castiglione in Teverina" = Piazza Maggiore


def rgb(h):
    h = h.lstrip("#"); return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def colored(m, c):
    m.visual = trimesh.visual.ColorVisuals(m, face_colors=np.tile(np.r_[c, 255], (len(m.faces), 1)).astype(np.uint8))
    return m


class Frame:
    def __init__(self, p, q, z0):
        p, q = np.asarray(p, float), np.asarray(q, float)
        self.p, self.L = p, float(np.hypot(*(q - p)))
        self.t = (q - p) / self.L; self.n = np.array([self.t[1], -self.t[0]]); self.z0 = z0
        T = np.eye(4); T[:3, 0] = [*self.t, 0]; T[:3, 1] = [0, 0, 1]; T[:3, 2] = [*self.n, 0]; T[:3, 3] = [p[0], p[1], z0]
        self.T = T
        S = np.eye(4); S[:3, 0] = [*self.n, 0]; S[:3, 1] = [0, 0, 1]; S[:3, 2] = [*self.t, 0]; S[:3, 3] = [p[0], p[1], z0]
        self.S = S

    def xy(self, u, w):
        return self.p + self.t * u + self.n * w

    def prof(self, poly, w0, w1, c):
        """Polygon in the (u, v) plane extruded from w0 to w1 (offset 3 cm off the wall to avoid z-fighting)."""
        w0, w1 = w0 + 0.03, w1 + 0.03
        out = []
        for g in getattr(poly, "geoms", [poly]):
            if g.is_empty or g.geom_type != "Polygon" or g.area < 1e-4: continue
            m = trimesh.creation.extrude_polygon(g, w1 - w0); m.apply_translation((0, 0, w0)); m.apply_transform(self.T)
            out.append(colored(m, c))
        return out

    def side(self, poly_wv, u0, u1, c):
        """Polygon in the (w, v) plane extruded along u (perpendicular to the facade, e.g. flags)."""
        m = trimesh.creation.extrude_polygon(poly_wv, u1 - u0); m.apply_translation((0, 0, u0)); m.apply_transform(self.S)
        return [colored(m, c)]

    def box(self, u0, u1, v0, v1, w0, w1, c):
        return self.prof(sbox(u0, v0, u1, v1), w0, w1, c)

    def plan(self, pts_uw):
        return Polygon([self.xy(u, w) for u, w in pts_uw])


def arch(uc, w, v0, vs):
    r = w / 2
    return sbox(uc - r, v0, uc + r, vs).union(Point(uc, vs).buffer(r, resolution=12))


def window(F, shape, w0, frame_c, glass_c, frame_w=0.12, surround=None, surround_w=0.2, surround_c=None, mull_c=None):
    parts = []
    if surround:
        parts += F.prof(shape.buffer(surround_w + frame_w, join_style=2).difference(shape.buffer(frame_w, join_style=2)), w0, w0 + surround, surround_c)
    parts += F.prof(shape.buffer(frame_w, join_style=2).difference(shape), w0, w0 + 0.08, frame_c)
    parts += F.prof(shape, w0, w0 + 0.02, glass_c)
    if mull_c is not None:
        u0, v0, u1, v1 = shape.bounds; uc = (u0 + u1) / 2; vt = v0 + (v1 - v0) * 0.68
        parts += F.box(uc - 0.03, uc + 0.03, v0, v1, w0, w0 + 0.05, mull_c)
        parts += F.box(u0, u1, vt - 0.03, vt + 0.03, w0, w0 + 0.05, mull_c)
    return parts


def facing_edges(units, others, P=PIAZZA, min_len=2.0):
    """Edges of the units' union outline that look onto P with a free line of sight, longest first."""
    U = unary_union([g.buffer(0.25, join_style=2) for g in units.geometry]).buffer(-0.25, join_style=2)
    U = max(getattr(U, "geoms", [U]), key=lambda g: g.area)
    O = unary_union([g for g in others if g.distance(U) < 60])
    ring = np.asarray(U.simplify(0.3).exterior.coords)
    if not Polygon(ring).exterior.is_ccw: ring = ring[::-1]
    out = []
    for i in range(len(ring) - 1):
        p, q = ring[i], ring[i + 1]; L = np.hypot(*(q - p))
        if L < min_len: continue
        n = np.array([q[1] - p[1], -(q[0] - p[0])]) / L; m = (p + q) / 2; to = P - m
        if n @ to / np.hypot(*to) < 0.3 or LineString([m + n * 0.5, P]).intersects(O): continue
        out.append((p, q))
    return sorted(out, key=lambda e: -np.hypot(*(e[1] - e[0]))), U


class Result:
    def __init__(self):
        self.parts, self.eaves, self.skip, self.skip_roof, self.plain, self.style, self.extra_roofs = {}, {}, set(), set(), {}, {}, {}

    def add(self, bid, parts): self.parts.setdefault(bid, []).extend(parts)


# ------------------------------------------------------------------------------------------------ chiesa
CH = dict(wall=rgb("#D9C7A7"), trim=rgb("#E8E3D9"), base=rgb("#C9B99D"), door=rgb("#263C39"), portal=rgb("#D6C7AD"),
          glass=rgb("#263B4A"), metal=rgb("#55534B"), bronze=rgb("#49463D"), clockring=rgb("#B9AA91"), dark=rgb("#293A43"),
          roof=rgb("#8C6A52"), hands=rgb("#292929"))


def build_chiesa(res, b, others, O3, roof_fn):
    ox, oy, oz = O3; o = np.array([ox, oy])
    nave_ids, tower_id = ["CTV_01173", "CTV_01174", "CTV_01175"], "CTV_00011"
    units = b[b.building_id.isin(nave_ids + [tower_id])]
    edges, _ = facing_edges(units, others)
    p, q = edges[0]
    nave = b[b.building_id.isin(nave_ids)]
    gz = float(nave.ground_elevation_m.median()) - oz
    F = Frame(p - o, q - o, gz)
    tw = b[b.building_id == tower_id].iloc[0]
    tpoly = affinity.translate(tw.geometry, -ox, -oy)
    tpoly = tpoly.geoms[0] if tpoly.geom_type == "MultiPolygon" else tpoly
    tu = [(np.array(c) - F.p) @ F.t for c in tpoly.exterior.coords]
    Wf = max(min(tu), 8.0)                                     # facade proper ends where the bell tower starts
    c = Wf / 2; up = 4.7                                       # half width of the upper order
    C = CH; parts = []
    # nave walls end at 11 m under a steep roof hidden behind the facade screen
    for i in nave_ids: res.skip_roof.add(i)
    Npoly = unary_union([affinity.translate(g, -ox, -oy).buffer(0.05) for g in nave.geometry]).buffer(-0.05)
    ze = float(nave.eaves_elevation_m.median()) - oz
    for i in nave_ids: res.eaves[i] = ze
    res.extra_roofs[nave_ids[1]] = (Npoly, ze, 6.0, "roof_coppi")
    # screen silhouette: lower order + upper order + pediment + volutes
    vol_l = Polygon([(u, 11.3 + 5.7 * ((u - 0.4) / (c - up - 0.4)) ** 0.5) for u in np.linspace(0.4, c - up, 14)] + [(c - up, 11.3), (0.4, 11.3)])
    vol_r = affinity.scale(vol_l, xfact=-1, origin=(c, 0))
    S = unary_union([sbox(0, -0.3, Wf, 11.3), sbox(c - up, 11.3, c + up, 17.0), Polygon([(c - 5.0, 17.0), (c + 5.0, 17.0), (c, 20.3)]), vol_l, vol_r])
    parts += F.prof(S, 0, 0.25, C["wall"])
    W0 = 0.25
    parts += F.box(-0.05, Wf + 0.05, -0.3, 0.8, W0, W0 + 0.15, C["base"])                         # plinth
    pil = [0.45, c - up + 0.45, c + up - 0.45, Wf - 0.45]
    for u in pil:
        parts += F.box(u - 0.45, u + 0.45, 0.8, 10.5, W0, W0 + 0.25, C["trim"])
        parts += F.box(u - 0.6, u + 0.6, 0.8, 1.3, W0, W0 + 0.32, C["trim"])                        # base
        parts += F.box(u - 0.6, u + 0.6, 10.15, 10.5, W0, W0 + 0.32, C["trim"])                     # capital
    for u in pil[1:3]:
        parts += F.box(u - 0.4, u + 0.4, 11.3, 16.5, W0, W0 + 0.2, C["trim"])
        parts += F.box(u - 0.5, u + 0.5, 16.2, 16.5, W0, W0 + 0.28, C["trim"])
    parts += F.box(-0.1, Wf + 0.1, 10.5, 11.3, W0, W0 + 0.3, C["trim"])                           # entablature
    parts += F.box(-0.25, Wf + 0.25, 11.05, 11.35, W0, W0 + 0.5, C["trim"])                        # cornice lip
    parts += F.box(-0.1, Wf + 0.1, 6.0, 6.25, W0, W0 + 0.08, C["trim"])                            # stone band
    parts += F.box(c - up - 0.3, c + up + 0.3, 16.5, 17.05, W0, W0 + 0.4, C["trim"])               # upper cornice
    rak = Polygon([(c - 5.3, 16.95), (c + 5.3, 16.95), (c, 20.55)]).difference(Polygon([(c - 4.6, 17.25), (c + 4.6, 17.25), (c, 19.95)]))
    parts += F.prof(rak, W0, W0 + 0.4, C["trim"])                                                   # raking cornices
    for s in (-1, 1):                                                                                # volute scrolls
        parts += F.prof(Point(c + s * (c - 0.95), 11.85).buffer(0.55).difference(Point(c + s * (c - 0.95), 11.85).buffer(0.25)), W0, W0 + 0.15, C["trim"])
        edge = LineString([(u, 11.3 + 5.7 * ((u - 0.4) / (c - up - 0.4)) ** 0.5) for u in np.linspace(0.4, c - up, 14)])
        if s > 0: edge = affinity.scale(edge, xfact=-1, origin=(c, 0))
        parts += F.prof(edge.buffer(0.18, cap_style=2), W0, W0 + 0.2, C["trim"])
    parts += F.box(c - 0.08, c + 0.08, 20.3, 22.0, 0.05, 0.2, C["metal"]) + F.box(c - 0.5, c + 0.5, 21.25, 21.4, 0.05, 0.2, C["metal"])
    # central window (upper order) with carved surround and hood
    parts += window(F, sbox(c - 0.65, 12.3, c + 0.65, 14.7), W0, C["trim"], C["glass"], 0.1, surround=0.15, surround_w=0.25, surround_c=C["trim"], mull_c=C["trim"])
    parts += F.box(c - 1.15, c + 1.15, 15.0, 15.25, W0, W0 + 0.35, C["trim"])
    # main portal
    door = sbox(c - 1.1, 0.3, c + 1.1, 4.1)
    parts += F.prof(door, W0, W0 + 0.03, C["door"])
    parts += F.box(c - 0.03, c + 0.03, 0.3, 4.1, W0 + 0.03, W0 + 0.05, (20, 30, 28))
    for uu in (c - 0.55, c + 0.55):
        for v0 in (0.7, 2.5): parts += F.prof(sbox(uu - 0.35, v0, uu + 0.35, v0 + 1.3).exterior.buffer(0.04), W0 + 0.03, W0 + 0.06, (30, 45, 42))
    parts += F.prof(sbox(c - 1.55, 0.3, c + 1.55, 4.5).difference(door), W0, W0 + 0.28, C["portal"])
    parts += F.box(c - 1.75, c + 1.75, 4.5, 4.85, W0, W0 + 0.45, C["portal"])
    parts += F.prof(Polygon([(c - 1.85, 4.85), (c + 1.85, 4.85), (c, 5.8)]), W0, W0 + 0.35, C["portal"])
    parts += F.box(c - 0.05, c + 0.05, 5.8, 6.3, W0, W0 + 0.12, C["metal"]) + F.box(c - 0.2, c + 0.2, 6.05, 6.13, W0, W0 + 0.12, C["metal"])
    parts += F.box(c - 1.9, c + 1.9, -0.3, 0.15, W0, W0 + 1.2, C["base"]) + F.box(c - 1.7, c + 1.7, 0.15, 0.3, W0, W0 + 0.7, C["base"])
    for u in ((pil[0] + pil[1]) / 2, (pil[2] + pil[3]) / 2):                                       # small side openings
        parts += window(F, sbox(u - 0.4, 2.7, u + 0.4, 4.1), W0, C["trim"], C["glass"], 0.12)
    res.add(nave_ids[1], parts)
    res.plain.update({i: [LineString([p - o, q - o])] for i in nave_ids})
    for i in nave_ids: res.style[i] = "chiesa_lm"
    res.add(tower_id, bell_tower(tpoly, F, gz))
    res.skip.add(tower_id)
    for i in ["CTV_01176"]: res.style[i] = "chiesa_lm"


def bell_tower(tpoly, F, gz):
    C = CH; parts = []
    r = np.asarray(tpoly.minimum_rotated_rectangle.exterior.coords)[:4]
    R = Polygon(r)
    if not R.exterior.is_ccw: R = Polygon(r[::-1])
    rc = np.asarray(R.exterior.coords)
    ctr = np.array(R.centroid.coords[0])
    faces = [Frame(rc[i], rc[i + 1], gz) for i in range(4)]
    front = max(range(4), key=lambda i: faces[i].n @ F.n)
    pr = lambda poly, a, b_, c_: [colored(M07.prism(poly, a, b_), c_)]
    parts += pr(R, gz - 0.5, gz + 13.4, C["wall"])
    parts += pr(R.buffer(0.2, join_style=2), gz + 13.2, gz + 13.6, C["trim"])
    parts += pr(R, gz + 13.6, gz + 16.6, C["wall"])
    parts += pr(R.buffer(0.32, join_style=2), gz + 16.6, gz + 17.0, C["trim"])
    parts += pr(R.buffer(0.32, join_style=2), gz + 20.6, gz + 21.0, C["trim"])
    parts += pr(R.buffer(-0.62, join_style=2), gz + 16.95, gz + 17.05, C["wall"])                  # belfry floor
    for i, f in enumerate(faces):
        L = f.L
        parts += f.box(0, 0.55, 0.0, 13.2, 0, 0.12, C["trim"]) + f.box(L - 0.55, L, 0.0, 13.2, 0, 0.12, C["trim"])
        parts += f.prof(sbox(0.45, 13.85, L - 0.45, 16.35).difference(sbox(0.65, 14.05, L - 0.65, 16.15)), 0, 0.08, C["trim"])
        op = arch(L / 2, 2.1, 17.45, 19.45)
        parts += f.prof(sbox(0, 17.0, L, 20.6).difference(op), -0.6, 0, C["wall"])                 # open belfry
        parts += f.prof(op.buffer(0.2).difference(op).intersection(sbox(0, 17.45, L, 21)), 0, 0.1, C["trim"])
        parts += f.box(0.12, 0.6, 17.0, 20.45, 0, 0.12, C["trim"]) + f.box(L - 0.6, L - 0.12, 17.0, 20.45, 0, 0.12, C["trim"])
        if i == front:                                                                              # clock
            cc = (L / 2, 15.1)
            parts += f.prof(Point(cc).buffer(0.85, resolution=16), 0, 0.06, C["trim"])
            parts += f.prof(Point(cc).buffer(0.97, resolution=16).difference(Point(cc).buffer(0.85, resolution=16)), 0, 0.1, C["clockring"])
            for k in range(12):
                a = np.radians(k * 30); parts += f.prof(Point(cc[0] + 0.7 * np.sin(a), cc[1] + 0.7 * np.cos(a)).buffer(0.05, resolution=2), 0.06, 0.08, C["hands"])
            for ang, ln, wd in ((-60, 0.45, 0.05), (110, 0.68, 0.035)):
                hnd = affinity.rotate(sbox(-wd, 0, wd, ln), ang, origin=(0, 0)); parts += f.prof(affinity.translate(hnd, *cc), 0.06, 0.1, C["hands"])
    # bell inside the belfry
    bell = trimesh.creation.cone(0.62, 0.95, sections=16); bell.apply_translation((*ctr, gz + 18.4)); parts.append(colored(bell, C["bronze"]))
    parts.append(colored(trimesh.creation.box((1.6, 0.12, 0.12), transform=trimesh.transformations.translation_matrix((*ctr, gz + 19.45))), (70, 55, 40)))
    # octagonal drum with oculus, low pyramid roof, cross
    ang = np.degrees(np.arctan2(*(rc[1] - rc[0])[::-1]))
    oct_ = affinity.rotate(Point(ctr).buffer(1.95, resolution=2), 22.5 + ang, origin=tuple(ctr))
    parts += pr(oct_, gz + 21.0, gz + 21.9, C["wall"])
    parts += pr(oct_.buffer(0.15, join_style=2), gz + 21.85, gz + 22.0, C["trim"])
    ff = faces[front]; ap = 1.95 * np.cos(np.radians(22.5)); dw = (ctr - ff.p) @ ff.n + ap - 0.03
    parts += ff.prof(Point(ff.L / 2 + 0.0, 21.45).buffer(0.28, resolution=10), dw + 0.01, dw + 0.03, C["dark"])
    cone = trimesh.creation.cone(2.3, 1.8, sections=8)
    cone.apply_transform(trimesh.transformations.rotation_matrix(np.radians(22.5 + ang), (0, 0, 1))); cone.apply_translation((*ctr, gz + 22.0))
    parts.append(colored(cone, C["roof"]))
    parts.append(colored(trimesh.creation.box((0.12, 0.12, 1.5), transform=trimesh.transformations.translation_matrix((*ctr, gz + 24.4))), C["metal"]))
    parts.append(colored(trimesh.creation.box((0.7, 0.1, 0.1), transform=trimesh.transformations.translation_matrix((*ctr, gz + 24.6))), C["metal"]))
    return parts


# ------------------------------------------------------------------------------------------------ comune
CO = dict(wall=rgb("#D9C9AD"), brick=rgb("#9B684D"), stone=rgb("#A58C68"), arch=rgb("#A58A69"), frame=rgb("#704B37"),
          glass=rgb("#496477"), door=rgb("#463A30"), door2=rgb("#44382F"), plaque=rgb("#D6D0C4"), crest=rgb("#B64A32"), recess=(58, 50, 44))


def build_comune(res, b, others, O3, roof_fn):
    ox, oy, oz = O3; o = np.array([ox, oy]); bid = "CTV_01162"
    u_ = b[b.building_id == bid]; r = u_.iloc[0]
    edges, _ = facing_edges(u_, others)
    p, q = edges[0]
    gz = r.ground_elevation_m - oz; H = r.eaves_elevation_m - r.ground_elevation_m
    F = Frame(p - o, q - o, gz); W = F.L; C = CO; parts = []
    cols = [W * f for f in (0.14, 0.32, 0.5, 0.68, 0.86)]
    parts += F.box(0, W, -0.3, 0.45, 0, 0.12, C["stone"])                                         # plinth
    parts += F.box(-0.05, W + 0.05, 4.3, 4.6, 0, 0.14, C["stone"])                                 # moulding above arcade
    parts += F.box(-0.05, W + 0.05, 5.2, 5.42, 0, 0.08, C["brick"])                                # brick courses (sill lines)
    parts += F.box(-0.05, W + 0.05, 8.95, 9.17, 0, 0.08, C["brick"])
    parts += F.box(-0.15, W + 0.15, H - 0.45, H, 0, 0.3, C["brick"])                               # eaves cornice
    for k, uc in enumerate(cols):
        a = arch(uc, 2.3, 0, 2.6)
        parts += F.prof(a, 0, 0.02, C["recess"])
        parts += F.prof(a.buffer(0.28).difference(a).intersection(sbox(uc - 2, 0, uc + 2, 4.25)), 0, 0.12, C["arch"])
        if k == 2:
            parts += F.box(uc - 0.85, uc + 0.85, 0, 3.0, 0.02, 0.05, C["door"])
            parts += F.box(uc - 0.03, uc + 0.03, 0, 3.0, 0.05, 0.07, (30, 25, 20))
        else:
            parts += F.box(uc - 0.75, uc + 0.75, 0, 2.55, 0.02, 0.05, C["door2"])
        for v0, v1, sc in ((5.42, 7.75, 1.0), (9.17, 11.3, 1.0)):
            parts += window(F, sbox(uc - 0.55, v0, uc + 0.55, v1), 0, C["frame"], C["glass"], 0.08, surround=0.06, surround_w=0.2, surround_c=C["brick"], mull_c=C["frame"])
    for k in (0, 1, 3):                                                                              # stone plaques on the piers
        um = (cols[k] + cols[k + 1]) / 2; parts += F.box(um - 0.4, um + 0.4, 2.0, 2.5, 0, 0.04, C["plaque"])
    c = W / 2
    parts += F.prof(affinity.scale(Point(c, 4.85).buffer(0.32, resolution=12), 1.0, 1.25), 0, 0.12, C["crest"])
    parts += F.prof(affinity.scale(Point(c, 4.85).buffer(0.2, resolution=12), 1.0, 1.25), 0.12, 0.14, (220, 190, 80))
    # two flags (Italy, EU) on poles from the centre of the first floor
    for s, kind in ((-1, "it"), (1, "eu")):
        uu = c + s * 1.15
        pole = LineString([(0.05, 6.1), (1.7, 7.05)]).buffer(0.035, cap_style=2)
        parts += F.side(pole, uu - 0.035, uu + 0.035, (60, 60, 60))
        def band(w0, w1, col):
            v0 = 6.1 + (w0 - 0.05) * 0.575; v1 = 6.1 + (w1 - 0.05) * 0.575
            return F.side(Polygon([(w0, v0 - 0.02), (w1, v1 - 0.02), (w1, v1 - 0.9), (w0, v0 - 0.9)]), uu - 0.01, uu + 0.01, col)
        if kind == "it":
            for j, col in enumerate([(0, 140, 70), (245, 245, 245), (205, 33, 42)]): parts += band(0.3 + 0.45 * j, 0.75 + 0.45 * j, col)
        else:
            parts += band(0.3, 1.65, (0, 51, 153))
    res.add(bid, parts)
    res.plain[bid] = [LineString([p - o, q - o])]
    res.style[bid] = "comune_lm"; res.roof_style = getattr(res, "roof_style", {}); res.roof_style[bid] = "roof_coppi_scuro"


# ------------------------------------------------------------------------------------------------ castello
CA = dict(stone=rgb("#827B69"), tower=rgb("#777362"), frame=rgb("#64736F"), glass=rgb("#43585A"), door=rgb("#35413D"),
          surround=(150, 141, 120), roof=rgb("#514A3D"))


def build_castello(res, b, others, O3, roof_fn):
    ox, oy, oz = O3; o = np.array([ox, oy]); bid = "CTV_01166"
    u_ = b[b.building_id == bid]; r = u_.iloc[0]
    edges, U = facing_edges(u_, others)
    p, q = edges[0]                                            # main 28 m front (viewer's left = east)
    gz = r.ground_elevation_m - oz; H = r.eaves_elevation_m - r.ground_elevation_m
    F = Frame(p - o, q - o, gz); W = F.L; C = CA; parts = []
    fp = affinity.translate(U, -ox, -oy)
    # left tower: 6 x 6 m, flush with the front, battered base, Guelph battlements
    T = F.plan([(0, 0), (6.0, 0), (6.0, -6.0), (0, -6.0)]).intersection(fp.buffer(0.01))
    T = T if T.geom_type == "Polygon" else max(T.geoms, key=lambda g: g.area)
    th = max(H + 5.5, 19.0)
    parts.append(colored(M07.prism(T.buffer(0.04, join_style=2), gz - 0.5, gz + th), C["tower"]))
    for k, bw in enumerate((0.5, 0.34, 0.18)):
        parts.append(colored(M07.prism(T.buffer(bw, join_style=2), gz - 0.5, gz + 0.9 * (k + 1)), C["stone"]))
    ring = T.buffer(0.15, join_style=2).difference(T.buffer(-0.55, join_style=2))
    parts.append(colored(M07.prism(ring, gz + th, gz + th + 0.4), C["tower"]))
    tr = np.asarray(orient(T.buffer(0.15, join_style=2), 1.0).exterior.coords)
    for i in range(len(tr) - 1):
        a, b_ = tr[i], tr[i + 1]; L = np.hypot(*(b_ - a))
        if L < 1: continue
        fe = Frame(a, b_, gz)
        nm = max(2, int(round((L + 0.7) / 1.5)))
        step = L / nm
        for k in range(nm):
            u0 = k * step + (step - 0.8) / 2
            parts += fe.box(u0, u0 + 0.8, th + 0.4, th + 1.4, -0.6, 0, C["tower"])
    for v in (8.5, 13.5):
        parts += window(F, sbox(2.72, v, 3.28, v + 1.1), 0.05, C["frame"], C["glass"], 0.07, surround=0.1, surround_w=0.18, surround_c=C["surround"])
    td = arch(3.0, 1.3, 0.0, 2.0)
    parts += F.prof(td, 0.05, 0.08, C["door"]) + F.prof(td.buffer(0.3).difference(td).intersection(sbox(0, 0, 6, 4)), 0.05, 0.25, C["surround"])
    # main front: two rows of five windows, three openings at street level
    cols = [7.9, 12.1, 15.4, 18.8, 22.2]
    for k, uc in enumerate(cols):
        ww = 0.85 if k < 3 else 0.75
        for v0, hh in ((5.8, 1.7), (9.6, 1.6 if k < 3 else 1.4)):
            s_ = sbox(uc - ww / 2, v0, uc + ww / 2, v0 + hh)
            parts += window(F, s_, 0, C["frame"], C["glass"], 0.07, surround=0.12, surround_w=0.18, surround_c=C["surround"], mull_c=C["frame"])
            parts += F.box(uc - ww / 2 - 0.3, uc + ww / 2 + 0.3, v0 - 0.32, v0 - 0.18, 0, 0.22, C["surround"])
    d1 = arch(7.6, 1.5, 0, 2.4)
    parts += F.prof(d1, 0, 0.03, C["door"]) + F.prof(d1.buffer(0.32).difference(d1).intersection(sbox(5, 0, 10, 5)), 0, 0.2, C["surround"])
    d2 = sbox(14.65, 0, 16.15, 2.6)
    parts += F.prof(d2, 0, 0.03, C["door"]) + F.prof(d2.buffer(0.35, join_style=2).difference(d2).intersection(sbox(13, 0, 18, 4)), 0, 0.25, C["surround"])
    d3 = sbox(min(24.0, W - 1.5), 0.9, min(25.2, W - 0.3), 2.3)
    parts += F.prof(d3, 0, 0.03, (28, 32, 34)) + F.prof(d3.buffer(0.25, join_style=2).difference(d3), 0, 0.18, C["surround"])
    parts += F.box(0, W, -0.3, 0.5, 0, 0.1, C["surround"])
    # higher fortified block on the right (the north-west wing)
    loc = np.asarray(fp.exterior.coords)
    uu = (loc - F.p) @ F.t
    cut = F.plan([(W - 2.5, 9), (W + 40, 9), (W + 40, -14), (W - 2.5, -14)])
    RB = fp.intersection(cut)
    if not RB.is_empty:
        RB = RB if RB.geom_type == "Polygon" else max(RB.geoms, key=lambda g: g.area)
        top = H + 3.0
        parts.append(colored(M07.prism(RB.buffer(0.06, join_style=2), gz - 0.5, gz + top), C["stone"]))
        res.extra_roofs.setdefault(bid + "_rb", (RB.buffer(0.06, join_style=2), gz + top, 1.4, "roof_coppi_scuro"))
        for e in edges[1:]:
            fe = Frame(e[0] - o, e[1] - o, gz)
            if fe.L < 4: continue
            for v in (7.5, top - 3.0):
                parts += window(fe, sbox(fe.L / 2 - 0.3, v, fe.L / 2 + 0.3, v + 1.0), 0.08, C["frame"], C["glass"], 0.07, surround=0.1, surround_w=0.16, surround_c=C["surround"])
    res.add(bid, parts)
    res.plain[bid] = [LineString([e[0] - o, e[1] - o]) for e in edges]
    res.style[bid] = "castello_lm"; res.roof_style = getattr(res, "roof_style", {}); res.roof_style[bid] = "roof_coppi_scuro"


def build_all(b, O3, roof_fn):
    res = Result(); res.roof_style = {}
    ids = set()
    for fn, need in ((build_chiesa, ["CTV_01173", "CTV_01174", "CTV_01175", "CTV_00011"]), (build_comune, ["CTV_01162"]), (build_castello, ["CTV_01166"])):
        if not all((b.building_id == i).any() for i in need): print("  landmark skipped (units missing):", fn.__name__); continue
        others = [g for g, i in zip(b.geometry, b.building_id) if i not in set(need)]
        fn(res, b, others, O3, roof_fn); ids |= set(need)
        print("  landmark", fn.__name__[6:], "parts", sum(len(res.parts.get(i, [])) for i in need))
    return res
