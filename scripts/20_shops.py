"""20 — Shops on the map (bars etc.) from data/annotations/overrides/shops/shops.json.

For each shop: pick the building (explicit id, or nearest building to the ANNCSU civic point), find its wall that faces the
named street, and build a stylised shop front on the ground floor of that wall:
  bar: glazed front with door, painted sign board with the bar name, striped awning, wall lamps,
       outdoor tables + chairs + parasol, menu board, plant pots.
Writes outputs/map/shops.glb (one node per shop), outputs/map/shops.json (name/type/position for the viewer search & labels),
and extra walk-mode obstacles into outputs/map/shops_collision.json.
Shop identity/addresses: public listings (see shops.json "sources"). Shop-front design is an interpretation.
"""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, geopandas as gpd, trimesh
from shapely.geometry import Point, Polygon, LineString, box as sbox
from shapely import affinity
from PIL import Image, ImageDraw, ImageFont
import terrain_sampler as TS

CFG = ROOT / "data" / "annotations" / "overrides" / "shops" / "shops.json"
MAP = OUTPUTS / "map"
TEX = MAP / "tex_shops"; TEX.mkdir(parents=True, exist_ok=True)
O = json.loads((OUTPUTS / "origin.json").read_text())
OX, OY, OZ = O["origin_x"], O["origin_y"], O["origin_z"]
Y_UP = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], float)
FONT = "/System/Library/Fonts/Supplemental/Arial Rounded Bold.ttf"


def col(m, c):
    m.visual = trimesh.visual.ColorVisuals(m, face_colors=np.tile(np.r_[c, 255], (len(m.faces), 1)).astype(np.uint8)); return m


class Wall:
    """Local frame on a wall: u along the wall (viewer's left -> right), v up from z0, w outwards."""
    def __init__(self, p, q, z0):
        self.p = np.asarray(p, float); q = np.asarray(q, float); self.L = float(np.hypot(*(q - self.p)))
        self.t = (q - self.p) / self.L; self.n = np.array([self.t[1], -self.t[0]]); self.z0 = z0
        T = np.eye(4); T[:3, 0] = [*self.t, 0]; T[:3, 1] = [*self.n, 0]; T[:3, 2] = [0, 0, 1]; T[:3, 3] = [self.p[0] - OX, self.p[1] - OY, z0 - OZ]
        self.T = T

    def place(self, m, u, w, v=0.0, yaw=0.0):
        m.apply_transform(trimesh.transformations.rotation_matrix(yaw, (0, 0, 1)))
        m.apply_translation((u, w, v)); m.apply_transform(self.T); return m

    def box(self, u0, u1, v0, v1, w0, w1, c):
        m = trimesh.creation.box((u1 - u0, w1 - w0, v1 - v0)); m.apply_translation(((u0 + u1) / 2, (w0 + w1) / 2, (v0 + v1) / 2))
        m.apply_transform(self.T); return col(m, c)

    def xy(self, u, w): return self.p + self.t * u + self.n * w


def sign_texture(name, fname, bg=(28, 62, 46), fg=(242, 226, 180)):
    W, H = 1024, 160
    img = Image.new("RGB", (W, H), bg); d = ImageDraw.Draw(img)
    d.rectangle([6, 6, W - 7, H - 7], outline=(200, 170, 90), width=6)
    size = 96
    while size > 30:
        f = ImageFont.truetype(FONT, size); bb = d.textbbox((0, 0), name.upper(), font=f)
        if bb[2] - bb[0] < W - 80: break
        size -= 4
    d.text(((W - (bb[2] - bb[0])) / 2 - bb[0], (H - (bb[3] - bb[1])) / 2 - bb[1]), name.upper(), font=f, fill=fg)
    img.save(TEX / fname, quality=92)
    return trimesh.visual.material.SimpleMaterial(image=Image.open(TEX / fname), diffuse=(255, 255, 255, 255))


def textured_quad(W, u0, u1, v0, v1, w, mat):
    V = np.array([(u0, w, v0), (u1, w, v0), (u1, w, v1), (u0, w, v1)], float)
    m = trimesh.Trimesh(V, [(0, 2, 1), (0, 3, 2)], process=False)
    m.visual = trimesh.visual.TextureVisuals(uv=np.array([(0, 0), (1, 0), (1, 1), (0, 1)], float), material=mat)
    m.apply_transform(W.T); return m


def chair(c):
    P = [col(trimesh.creation.box((0.42, 0.42, 0.04), transform=trimesh.transformations.translation_matrix((0, 0, 0.45))), c),
         col(trimesh.creation.box((0.42, 0.04, 0.45), transform=trimesh.transformations.translation_matrix((0, 0.2, 0.68))), c)]
    for x in (-0.18, 0.18):
        for y in (-0.18, 0.18): P.append(col(trimesh.creation.cylinder(0.018, 0.45, transform=trimesh.transformations.translation_matrix((x, y, 0.225))), (60, 60, 62)))
    return trimesh.util.concatenate(P)


def table():
    top = col(trimesh.creation.cylinder(0.34, 0.03, sections=20, transform=trimesh.transformations.translation_matrix((0, 0, 0.74))), (235, 235, 230))
    leg = col(trimesh.creation.cylinder(0.035, 0.74, transform=trimesh.transformations.translation_matrix((0, 0, 0.37))), (50, 50, 52))
    foot = col(trimesh.creation.cylinder(0.22, 0.03, sections=16, transform=trimesh.transformations.translation_matrix((0, 0, 0.015))), (50, 50, 52))
    return trimesh.util.concatenate([top, leg, foot])


def parasol(c):
    pole = col(trimesh.creation.cylinder(0.03, 2.3, transform=trimesh.transformations.translation_matrix((0, 0, 1.15))), (230, 230, 225))
    cn = trimesh.creation.cone(1.35, 0.45, sections=8); cn.apply_translation((0, 0, 2.05)); col(cn, c)
    return trimesh.util.concatenate([pole, cn])


STYLE = {   # sign bg, sign fg, awning stripes, frame colour, chair colour, terrace?, extra
    "bar":          dict(bg=(28, 62, 46),   fg=(242, 226, 180), awn=((28, 82, 58), (236, 232, 220)), frame=(40, 52, 46), chair=(170, 40, 36), terrace=True),
    "vineria":      dict(bg=(92, 26, 38),   fg=(240, 214, 160), awn=((110, 30, 44), (226, 206, 170)), frame=(60, 36, 28), chair=(80, 50, 30), terrace=True, barrels=True),
    "banca":        dict(bg=(18, 52, 110),  fg=(255, 255, 255), awn=None, frame=(150, 150, 150), terrace=False, atm=True, stone=(196, 190, 180)),
    "farmacia":     dict(bg=(245, 245, 240), fg=(20, 130, 60),  awn=((20, 130, 60), (240, 240, 235)), frame=(220, 222, 220), terrace=False, cross=True),
    "macelleria":   dict(bg=(150, 24, 30),  fg=(255, 240, 230), awn=((160, 26, 32), (245, 240, 235)), frame=(70, 30, 30), terrace=False, counter=(230, 230, 230)),
    "cartoleria":   dict(bg=(240, 190, 40), fg=(30, 40, 80),    awn=((36, 80, 160), (245, 205, 60)), frame=(36, 48, 90), terrace=False, racks=True),
    "parrucchiere": dict(bg=(30, 30, 34),   fg=(240, 200, 220), awn=None, frame=(30, 30, 34), terrace=False, pole=True),
}


def bar_front(W, u0, u1, shop, sign_mat, ground_out):
    """Ground-floor bar front on wall W between u0..u1 (metres), plus terrace in front of it."""
    P = []; uc = (u0 + u1) / 2; L = u1 - u0
    S = STYLE.get(shop["type"], STYLE["bar"]); top = shop.get("_top", 3.1); base = shop.get("_base", 0.0)
    gh = max(2.2, top - 0.6 - base)                                                                     # glazing height inside the drawn area
    frame, glass, wood = S["frame"], (70, 92, 104), (96, 62, 40)
    awn1, awn2 = S["awn"] if S["awn"] else (None, None)
    if S.get("stone"): P.append(W.box(u0 - 0.35, u1 + 0.35, base, top + 0.1, 0.0, 0.12, S["stone"]))    # stone-clad bank front
    P.append(W.box(u0 - 0.15, u1 + 0.15, base, base + gh + 0.45, 0.0, 0.08, frame))                     # shopfront surround
    P.append(W.box(u0, u1, base + 0.35, base + gh, 0.08, 0.1, glass))                                   # glazing
    P.append(W.box(u0, u1, base, base + 0.35, 0.08, 0.14, (70, 68, 66)))                                # stall riser
    for u in np.linspace(u0, u1, max(3, int(L / 1.3) + 1)): P.append(W.box(u - 0.04, u + 0.04, base + 0.35, base + gh, 0.1, 0.14, frame))   # mullions
    P.append(W.box(uc - 0.55, uc + 0.55, base + 0.02, base + 2.3, 0.1, 0.13, wood if shop["type"] in ("bar", "vineria", "macelleria") else frame))   # door
    P.append(W.box(uc - 0.45, uc + 0.45, base + 0.9, base + 2.15, 0.13, 0.14, glass))
    P.append(W.box(uc + 0.3, uc + 0.36, base + 1.0, base + 1.4, 0.14, 0.2, (190, 160, 80)))            # handle
    sb0, sb1 = base + gh + 0.5, min(top, base + gh + 1.05)
    if sb1 - sb0 < 0.35: sb1 = sb0 + 0.45
    P.append(textured_quad(W, u0 - 0.1, u1 + 0.1, sb0, sb1, 0.2, sign_mat))                            # sign board
    P.append(W.box(u0 - 0.15, u1 + 0.15, sb0 - 0.04, sb0, 0.08, 0.24, frame)); P.append(W.box(u0 - 0.15, u1 + 0.15, sb1, sb1 + 0.04, 0.08, 0.24, frame))
    # shop-specific interior / details visible through the window
    if S.get("counter"):                                                                                 # butcher: white counter + hanging hams
        P.append(W.box(u0 + 0.3, u1 - 0.3, base, base + 1.0, -0.9, -0.3, S["counter"]))
        for u in np.arange(u0 + 0.6, u1 - 0.4, 0.7): P.append(W.box(u - 0.12, u + 0.12, base + 1.6, base + 2.2, -0.5, -0.3, (140, 60, 50)))
    if S.get("racks"):                                                                                   # stationery: coloured shelves behind the glass
        for k, u in enumerate(np.arange(u0 + 0.3, u1 - 0.3, 0.5)):
            for j, v in enumerate((0.6, 1.2, 1.8)): P.append(W.box(u, u + 0.42, base + v, base + v + 0.35, -0.45, -0.15, [(220, 60, 60), (60, 120, 200), (240, 200, 50), (70, 160, 90)][(k + j) % 4]))
    if S.get("atm"):                                                                                     # bank: ATM beside the door + brass plate
        P.append(W.box(u1 + 0.05, u1 + 0.75, base + 0.8, base + 1.8, 0.1, 0.25, (60, 64, 70))); P.append(W.box(u1 + 0.15, u1 + 0.65, base + 1.35, base + 1.7, 0.25, 0.27, (90, 160, 210)))
        P.append(W.box(uc - 1.4, uc - 0.75, base + 1.3, base + 1.75, 0.08, 0.1, (190, 160, 80)))
    if S.get("cross"):                                                                                   # pharmacy: green cross sign projecting from the wall
        cx = u1 + 0.6; cz = base + gh + 0.6
        P.append(W.box(cx - 0.04, cx + 0.04, cz - 0.05, cz + 0.05, 0.0, 0.45, (60, 60, 60)))
        P.append(W.box(cx - 0.05, cx + 0.05, cz - 0.4, cz + 0.4, 0.45, 0.95, (30, 190, 80))); P.append(W.box(cx - 0.05, cx + 0.05, cz - 0.13, cz + 0.13, 0.32, 1.08, (30, 190, 80)))
    if S.get("pole"):                                                                                    # barber pole
        pole = trimesh.creation.cylinder(0.09, 0.9, sections=12); pole.apply_translation((u1 + 0.4, 0.2, base + 1.9)); pole.apply_transform(W.T)
        n = len(pole.faces); fc = np.array([(200, 30, 40, 255) if (f // 2) % 3 == 0 else ((30, 60, 160, 255) if (f // 2) % 3 == 1 else (245, 245, 245, 255)) for f in range(n)], np.uint8)
        pole.visual = trimesh.visual.ColorVisuals(pole, face_colors=fc); P.append(pole)
    if S.get("barrels"):
        for u in (u0 - 0.6, u1 + 0.6):
            b_ = trimesh.creation.cylinder(0.32, 0.85, sections=14); b_.apply_translation((u, 0.45, base + 0.43)); b_.apply_transform(W.T); P.append(col(b_, (110, 70, 40)))
            t_ = trimesh.creation.cylinder(0.34, 0.04, sections=14); t_.apply_translation((u, 0.45, base + 0.88)); t_.apply_transform(W.T); P.append(col(t_, (60, 60, 60)))
    for u in (u0 - 0.4, u1 + 0.4):                                                                     # wall lanterns
        if S.get("pole") and u > uc or S.get("atm") and u > uc or S.get("cross") and u > uc: continue
        P.append(W.box(u - 0.06, u + 0.06, base + 2.2, base + 2.6, 0.08, 0.3, (30, 30, 32))); P.append(W.box(u - 0.1, u + 0.1, base + 2.25, base + 2.5, 0.22, 0.38, (255, 226, 150)))
    obstacles = []
    if awn1 is None: return P, obstacles
    za = sb0 + 0.05
    n_str = max(6, int(L / 0.45))
    for k in range(n_str):
        a, b = u0 + L * k / n_str, u0 + L * (k + 1) / n_str
        V = np.array([(a, 0.25, za), (b, 0.25, za), (b, 1.75, za - 0.7), (a, 1.75, za - 0.7)], float)
        m = trimesh.Trimesh(V, [(0, 1, 2), (0, 2, 3), (0, 2, 1), (0, 3, 2)], process=False); m.apply_transform(W.T)
        P.append(col(m, awn1 if k % 2 else awn2))
    for k in range(n_str):                                                                              # scalloped valance
        a = u0 + L * (k + 0.5) / n_str
        V = np.array([(a - L / n_str / 2, 1.75, za - 0.7), (a + L / n_str / 2, 1.75, za - 0.7), (a, 1.76, za - 0.9)], float)
        m = trimesh.Trimesh(V, [(0, 1, 2), (0, 2, 1)], process=False); m.apply_transform(W.T); P.append(col(m, awn1 if k % 2 else awn2))
    if not S.get("terrace"): return P, obstacles
    # terrace: tables + chairs + parasols, menu board, pots (only where the ground in front is open)
    nt = max(1, min(4, int(L / 1.8)))
    for k in range(nt):
        u = u0 + L * (k + 0.5) / nt; w = 2.6
        xy = W.xy(u, w)
        if not ground_out(xy): continue
        z = float(TS.sample(OUTPUTS, [xy[0]], [xy[1]])[0])
        dv = z - W.z0
        P.append(W.place(table(), u, w, dv))
        for s in (-1, 1): P.append(W.place(chair(S["chair"] if shop["name"] != "Bar Lillo" else (40, 90, 150)), u + s * 0.55, w, dv, yaw=np.pi / 2 * s))
        if k % 2 == 0: P.append(W.place(parasol(awn1 if k % 4 == 0 else (190, 60, 50)), u, w, dv))
        obstacles.append(Point(xy).buffer(0.75))
    mb = W.xy(u1 + 0.8, 0.6)
    if ground_out(mb):
        z = float(TS.sample(OUTPUTS, [mb[0]], [mb[1]])[0]) - W.z0
        board = trimesh.util.concatenate([col(trimesh.creation.box((0.6, 0.05, 0.9), transform=trimesh.transformations.translation_matrix((0, 0, 0.55))), (30, 34, 32)),
                                          col(trimesh.creation.box((0.5, 0.06, 0.7), transform=trimesh.transformations.translation_matrix((0, 0, 0.58))), (40, 44, 40))])
        P.append(W.place(board, u1 + 0.8, 0.6, z))
    for u in (u0 - 0.5, u1 + 0.3):
        xy = W.xy(u, 0.45)
        if not ground_out(xy): continue
        z = float(TS.sample(OUTPUTS, [xy[0]], [xy[1]])[0]) - W.z0
        pot = col(trimesh.creation.cylinder(0.25, 0.45, sections=12, transform=trimesh.transformations.translation_matrix((0, 0, 0.225))), (160, 88, 56))
        bush = trimesh.creation.icosphere(1, 0.38); bush.apply_translation((0, 0, 0.75)); col(bush, (70, 120, 55))
        P.append(W.place(trimesh.util.concatenate([pot, bush]), u, 0.45, z))
    return P, obstacles


def main():
    cfg = json.loads(CFG.read_text())
    b = gpd.read_file(PROCESSED / "castiglione_buildings.gpkg", layer="buildings")
    b = b[~b.underground.fillna(False).astype(bool)]
    st = gpd.read_file(PROCESSED / "castiglione_streets.gpkg", layer="streets")
    allb = b.geometry.union_all()
    scene = trimesh.Scene(); places = []; coll = {"polys": [], "walls": []}
    for shop in cfg["shops"]:
        if shop.get("building"): r = b[b.building_id == shop["building"]].iloc[0]
        else:
            p = Point(shop["en"]); r = b.loc[b.distance(p).idxmin()]
        g = r.geometry; g = max(getattr(g, "geoms", [g]), key=lambda x: x.area)
        street = st[st.name == shop.get("street")]
        target = Point(shop["en"]) if shop.get("en") else None
        sline = street.geometry.union_all() if len(street) else None
        civic_axis = False
        if sline is None and shop.get("street"):                                   # no street centreline: use the ANNCSU civics of that street as its axis
            civ = gpd.read_file(PROCESSED / "castiglione_streets.gpkg", layer="anncsu_civici")
            civ = civ[(civ.name == shop.get("street")) & ~civ.placeholder.astype(bool)]
            if len(civ) >= 2:
                pts = sorted([(g.y, g.x) for g in civ.geometry]); sline = LineString([(x, y) for y, x in pts]); civic_axis = True
        ring = np.asarray(g.exterior.coords)[:, :2]
        if not Polygon(ring).exterior.is_ccw: ring = ring[::-1]
        best, bs = None, -1e9
        for i in range(len(ring) - 1):
            p_, q_ = ring[i], ring[i + 1]; L = np.hypot(*(q_ - p_))
            if L < 3.0: continue
            n = np.array([q_[1] - p_[1], -(q_[0] - p_[0])]) / L; m = (p_ + q_) / 2
            if allb.contains(Point(m + n * 0.6)): continue                                   # party wall
            seg = LineString([p_, q_])
            if civic_axis:                                   # civic points sit on the facades: nearest wall to the civic line
                sc = -3.0 * seg.distance(sline) + min(L, 8)
            else:
                ref = target if target is not None else (sline.interpolate(sline.project(Point(m))) if sline is not None else None)
                if ref is None: sc = L
                else:
                    to = np.array(ref.coords[0]) - m; d = np.hypot(*to)
                    sc = (n @ to) / max(d, 0.1) * 10 - d * 0.5 + 2.0 * min(L, 8)
            if sc > bs: bs, best = sc, (p_, q_)
        p_, q_ = best
        if shop.get("facade"):                       # area drawn by the user on the wall: use its extent along the facade + its height
            F = np.array(shop["facade"]["points"]); nrm = np.array(shop["facade"]["normal"][:2]); nrm /= np.hypot(*nrm)
            # wall of the footprint closest to the drawn points with a matching outward normal
            cand = []
            for i in range(len(ring) - 1):
                a_, b_ = ring[i], ring[i + 1]; L = np.hypot(*(b_ - a_))
                if L < 0.5: continue
                n_ = np.array([b_[1] - a_[1], -(b_[0] - a_[0])]) / L
                d_ = LineString([a_, b_]).distance(Point(F[:, :2].mean(0)))
                cand.append((d_ - 2 * (n_ @ nrm), a_, b_))
            _, p_, q_ = min(cand, key=lambda c: c[0])
            # merge collinear neighbours (footprints often split one facade into several segments)
            t_ = (q_ - p_) / np.hypot(*(q_ - p_)); n0 = np.array([t_[1], -t_[0]])
            pts_ = [tuple(x) for x in ring[:-1]]; k0 = pts_.index(tuple(p_)); N_ = len(pts_)
            a_i, b_i = k0, (k0 + 1) % N_
            for _ in range(N_):
                prv = np.array(pts_[(a_i - 1) % N_]); cur = np.array(pts_[a_i]); d_ = cur - prv; l_ = np.hypot(*d_)
                if l_ > 1e-6 and abs(np.array([d_[1], -d_[0]]) / l_ @ n0) > 0.98 and abs((cur - p_) @ n0) < 0.4: a_i = (a_i - 1) % N_
                else: break
            for _ in range(N_):
                cur = np.array(pts_[b_i]); nxt = np.array(pts_[(b_i + 1) % N_]); d_ = nxt - cur; l_ = np.hypot(*d_)
                if l_ > 1e-6 and abs(np.array([d_[1], -d_[0]]) / l_ @ n0) > 0.98 and abs((nxt - p_) @ n0) < 0.4: b_i = (b_i + 1) % N_
                else: break
            p_, q_ = np.array(pts_[a_i]), np.array(pts_[b_i])
            t_ = (q_ - p_) / np.hypot(*(q_ - p_)); us = (F[:, :2] - p_) @ t_
        gz = float(np.nanmedian(TS.sample(OUTPUTS, [p_[0], q_[0], (p_[0] + q_[0]) / 2], [p_[1], q_[1], (p_[1] + q_[1]) / 2])))
        W = Wall(p_, q_, min(r.ground_elevation_m, gz) if np.isfinite(gz) else r.ground_elevation_m)
        if shop.get("facade"):
            u0, u1 = max(0.2, float(us.min())), min(W.L - 0.2, float(us.max()))
            if u1 - u0 < 1.6: c_ = (u0 + u1) / 2; u0, u1 = c_ - 0.8, c_ + 0.8
            Lf = u1 - u0
            shop["_top"] = float(F[:, 2].max() - W.z0); shop["_base"] = max(0.0, float(F[:, 2].min() - W.z0) - 0.1) if F[:, 2].min() - W.z0 > 1.2 else 0.0
        else:
            Lf = min(W.L - 1.0, 7.0); u0 = (W.L - Lf) / 2; u1 = u0 + Lf
        St = STYLE.get(shop["type"], STYLE["bar"])
        bg = (24, 50, 92) if shop["name"] == "Bar Lillo" else St["bg"]
        mat = sign_texture(shop["name"], "sign_" + "".join(ch if ch.isalnum() else "_" for ch in shop["name"].lower()) + ".jpg", bg=bg, fg=St["fg"])
        free = lambda xy: not allb.contains(Point(xy).buffer(0.35))
        parts, obst = bar_front(W, u0, u1, shop, mat, free)
        for k, m in enumerate(parts):
            m.apply_transform(Y_UP); scene.add_geometry(m, node_name=f"shop_{shop['name']}__{k}", geom_name=f"shop_{shop['name']}__{k}")
        for o in obst: coll["polys"].append([v for xy in o.exterior.coords for v in (round(xy[0] - OX, 2), round(-(xy[1] - OY), 2))])
        front = W.xy((u0 + u1) / 2, 2.0)
        z = float(TS.sample(OUTPUTS, [front[0]], [front[1]])[0])
        places.append({"name": shop["name"], "category": shop["type"], "note": shop.get("note"), "x": round(front[0] - OX, 2), "y": round(z - OZ, 2), "z": round(-(front[1] - OY), 2),
                       "e": round(front[0], 1), "n": round(front[1], 1), "source": ("listings: " + shop["address"]) if shop.get("address") else "user note (facade area)", "building": r.building_id})
        print(f"  {shop['name']}: building {r.building_id}, wall {W.L:.1f} m, front {Lf:.1f} m, {len(obst)} tables, at E{front[0]:.0f} N{front[1]:.0f}")
    scene.export(MAP / "shops.glb", include_normals=True)
    (MAP / "shops.json").write_text(json.dumps(places, ensure_ascii=False, indent=1))
    (MAP / "shops_collision.json").write_text(json.dumps(coll))
    print("shops.glb", round((MAP / "shops.glb").stat().st_size / 1e6, 2), "MB")


if __name__ == "__main__":
    main()
