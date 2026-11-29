"""09 — Map enrichment from DBGT 2020 (all thematic layers) for the 3D viewer.

Outputs in outputs/map/:
  manifest.json            chunk grid, origin, minimap georeference, focus point
  terrain/<id>.f32         terrain heightfield per 500 m chunk (Float32, row-major north->south, Y-up metres - origin_z)
  tex/<id>_hi.jpg, _lo.jpg land-cover texture per chunk (hi: 0.24–1 m/px depending on density, lo: ~2 m/px)
  trees.bin                Float32 [x, y, z, height, crown_radius, type] per tree (scene coordinates)
  structures.glb           walls, retaining walls, fences, hedges, bridges, poles (one node per category)
  places.json              points of interest (DBGT + OSM). Street labels: scripts/10_streets.py
  minimap.jpg              overview map
Scene coordinates (same as castiglione_buildings.glb): x = E - origin_x, y = Z - origin_z, z = -(N - origin_y).

Terrain: TIN built from DBGT ground-only 3D vertices (spot heights except those on roofs/structures, contours,
breaklines, scarps, road/pedestrian/courtyard surfaces at grade, building base rings, water edges), resampled on a
regular grid per chunk (2.5 m in the centre, 5 m near buildings, 10 m elsewhere). Validated against LiDAR DTM samples.
"""
import sys, json, re, sqlite3, importlib, warnings
warnings.filterwarnings("ignore")
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, pandas as pd, geopandas as gpd, pyogrio, shapely, trimesh
from shapely.geometry import box, LineString, Point, Polygon, MultiPolygon
from shapely import affinity
from scipy.spatial import Delaunay
from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator
import rasterio.features as rf
from rasterio.transform import from_bounds
from PIL import Image

D = DBGT_DIR
MAP = OUTPUTS / "map"
(MAP / "terrain").mkdir(parents=True, exist_ok=True)
(MAP / "tex").mkdir(parents=True, exist_ok=True)
CH = 500.0
O = json.loads((OUTPUTS / "origin.json").read_text())
OX, OY, OZ = O["origin_x"], O["origin_y"], O["origin_z"]
RNG = np.random.default_rng(42)


def rd(name):
    return gpd.read_file(D / f"{name}.shp")


def tab(name, cols):
    return pyogrio.read_dataframe(D / f"{name}.dbf", read_geometry=False, columns=cols)


def flat(gs):
    return gpd.GeoSeries([shapely.force_2d(shapely.make_valid(g)) if g is not None else None for g in gs], crs=CRS)


def coords_of(geoms):
    out = []
    for g in geoms:
        if g is None:
            continue
        for p in getattr(g, "geoms", [g]):
            if p.geom_type == "Polygon":
                out.append(np.asarray(p.exterior.coords))
                out += [np.asarray(r.coords) for r in p.interiors]
            elif p.geom_type in ("LineString", "LinearRing"):
                out.append(np.asarray(p.coords))
            elif p.geom_type == "Point":
                out.append(np.asarray(p.coords))
    out = [c for c in out if c.ndim == 2 and c.shape[1] == 3]
    return np.vstack(out) if out else np.empty((0, 3))


# --------------------------------------------------------------------------------------------- palette
PAL = {
    "terreno": (204, 199, 160), "seminativo": (226, 215, 158), "vigneto": (192, 198, 116), "filare_vite": (128, 132, 70),
    "uliveto": (176, 181, 126), "frutteto": (163, 190, 108), "prato_agricolo": (188, 208, 138), "pascolo": (195, 205, 145),
    "incolto": (205, 195, 148), "bosco_conifere": (62, 100, 58), "bosco_latifoglie": (82, 120, 62), "arbusteto": (120, 146, 84),
    "bosco_altro": (92, 128, 70), "giardino": (138, 184, 102), "prato": (160, 202, 120), "area_alberata": (106, 150, 80),
    "aiuola": (148, 194, 108), "area_antropizzata": (205, 197, 181), "spazio_interno": (194, 186, 170),
    "piscina": (78, 178, 214), "campo_sportivo": (118, 184, 94), "attrezzatura": (172, 190, 150),
    "acqua": (98, 158, 204), "alveo": (156, 176, 172), "corso_acqua": (78, 138, 198),
    "sterrato": (196, 175, 134), "sentiero": (158, 124, 82), "area_stradale": (166, 164, 159),
    "strada_asfaltata": (118, 118, 121), "strada_sterrata": (184, 164, 126), "piazza": (184, 170, 150),
    "parcheggio": (140, 140, 143), "pertinenza": (162, 158, 150), "pertinenza_sterrata": (190, 172, 136),
    "marciapiede": (198, 192, 182), "gradinata": (176, 158, 134), "pedonale": (210, 196, 170),
    "edificio": (150, 138, 126), "scarpata": (146, 120, 88), "muro_sostegno": (104, 96, 88), "muro": (112, 102, 94),
    "recinzione": (96, 96, 96), "siepe": (66, 108, 58), "confine": (190, 60, 50),
}
CLS = {k: i + 1 for i, k in enumerate(PAL)}
PAL_ARR = np.zeros((len(PAL) + 1, 3), np.float32)
PAL_ARR[0] = PAL["terreno"]
for k, i in CLS.items():
    PAL_ARR[i] = PAL[k]
NATURAL = {CLS[k] for k in ("terreno", "seminativo", "vigneto", "uliveto", "frutteto", "prato_agricolo", "pascolo", "incolto",
                            "bosco_conifere", "bosco_latifoglie", "arbusteto", "bosco_altro", "giardino", "prato",
                            "area_alberata", "aiuola", "alveo", "scarpata")}

CL_AGR = {"01": "vigneto", "02": "frutteto", "03": "frutteto", "04": "uliveto", "05": "prato_agricolo", "07": "seminativo"}
BOSCO = {"01": "bosco_conifere", "02": "bosco_latifoglie", "04": "arbusteto"}
AR_VRD = {"01": "giardino", "02": "prato", "03": "area_alberata", "04": "aiuola"}


def ac_vei_cls(r):
    z, f = str(r.AC_VEI_ZON), str(r.AC_VEI_FON)
    if z == "0204": return "piazza"
    if z == "0301": return "parcheggio"
    if z == "0307": return "pertinenza" if f == "01" else "pertinenza_sterrata"
    return "strada_asfaltata" if f == "01" else "strada_sterrata"


def ac_ped_cls(z):
    return {"01": "marciapiede", "06": "gradinata"}.get(str(z), "pedonale")


def vineyard_rows(poly, spacing=2.6, width=0.7):
    rect = poly.minimum_rotated_rectangle
    c = np.asarray(rect.exterior.coords)
    e = [c[1] - c[0], c[2] - c[1]]
    v = e[0] if np.hypot(*e[0]) >= np.hypot(*e[1]) else e[1]
    ang = np.degrees(np.arctan2(v[1], v[0]))
    cx, cy = poly.centroid.x, poly.centroid.y
    R = max(poly.bounds[2] - poly.bounds[0], poly.bounds[3] - poly.bounds[1])
    lines = [LineString([(cx - R, cy + o), (cx + R, cy + o)]) for o in np.arange(-R, R, spacing)]
    ml = affinity.rotate(shapely.MultiLineString(lines), ang, origin=(cx, cy))
    return ml.intersection(poly.buffer(-0.5)).buffer(width / 2, cap_style=2)


# --------------------------------------------------------------------------------------------- layers
def build_landcover():
    L = []  # (geometry, class name, tint)

    def add(geoms, names, tint_sd=0.0):
        for g, n in zip(geoms, names):
            if g is None or g.is_empty or n is None:
                continue
            L.append((g, n, float(RNG.normal(1.0, tint_sd)) if tint_sd else 1.0))

    agr = rd("CL_AGR_CL_AGR_SUP").merge(tab("CL_AGR", ["CLASSID", "CL_AGR_TY"]), left_on="CLASSREF", right_on="CLASSID", how="left")
    agr["g"] = flat(agr.geometry)
    add(agr.g, agr.CL_AGR_TY.map(lambda t: CL_AGR.get(str(t), "seminativo")), 0.035)
    vin = agr[agr.CL_AGR_TY == "01"]
    add([vineyard_rows(p) for p in vin.g], ["filare_vite"] * len(vin))
    ps = rd("PS_INC"); add(flat(ps.geometry), ps.PS_INC_TY.map(lambda t: "pascolo" if str(t).startswith("01") else "incolto"), 0.03)
    bo = rd("BOSCO"); add(flat(bo.geometry), bo.BOSCO_TY.map(lambda t: BOSCO.get(str(t)[:2], "bosco_altro")), 0.04)
    vr = rd("AR_VRD_AR_VRD_SUP").merge(tab("AR_VRD", ["CLASSID", "AR_VRD_TY"]), left_on="CLASSREF", right_on="CLASSID", how="left")
    add(flat(vr.geometry), vr.AR_VRD_TY.map(lambda t: AR_VRD.get(str(t)[:2], "giardino")), 0.03)
    aa = rd("AATT"); add(flat(aa.geometry), aa.AATT_TY.map(lambda t: "spazio_interno" if str(t) == "06" else "area_antropizzata"), 0.02)
    at = rd("ATTR_SP"); add(flat(at.geometry), at.ATTR_SP_TY.map(lambda t: {"01": "piscina", "02": "campo_sportivo"}.get(str(t)[:2], "attrezzatura")))
    for l in ("ALVEO_ALVEO_SUP", "AB_CDA_AB_CDA_SUP"):
        g = rd(l); add(flat(g.geometry), ["alveo" if l.startswith("ALVEO") else "acqua"] * len(g))
    for l in ("SP_ACQ", "INVASO"):
        g = rd(l); add(flat(g.geometry), ["acqua"] * len(g))
    eid = rd("EL_IDR"); add([g.buffer(0.9) for g in flat(eid.geometry)], ["corso_acqua"] * len(eid))
    vm = rd("AR_VMS_AR_VMS_SUP_SR"); vm = vm[vm.AR_VMS_SED.astype(str).isin(["04", "01", "05"])]
    add(flat(vm.geometry), ["sterrato"] * len(vm), 0.02)
    ev = rd("EL_VMS"); add([g.buffer(0.7) for g in flat(ev.geometry)], ["sentiero"] * len(ev))
    st = rd("AR_STR_AR_STR_SUP_SR"); st = st[st.AR_STR_SED.astype(str) == "01"]
    add(flat(st.geometry), ["area_stradale"] * len(st))
    av = rd("AC_VEI_AC_VEI_SUP_SR"); av = av[av.AC_VEI_SED.astype(str) == "01"]
    add(flat(av.geometry), [ac_vei_cls(r) for r in av.itertuples()], 0.015)
    ap = rd("AC_PED_AC_PED_SUP_SR"); ap = ap[ap.AC_PED_SED.astype(str) == "01"]
    add(flat(ap.geometry), ap.AC_PED_ZON.map(ac_ped_cls), 0.01)
    for l in ("EDIFC_CR_EDF_ME", "EDI_MIN_CR_EDF_ME"):
        g = rd(l); add(flat(g.geometry), ["edificio"] * len(g))
    sc = rd("SCARPT_SCARPT_SUP_L"); add([g.buffer(0.35) for g in flat(sc.geometry)], ["scarpata"] * len(sc))
    ms = rd("MU_SOS_MSOS_SUP_L"); add([g.buffer(0.35) for g in flat(ms.geometry)], ["muro_sostegno"] * len(ms))
    md = rd("MU_DIV_MU_DIV_SUP_L"); add([g.buffer(0.3) for g in flat(md.geometry)], ["muro"] * len(md))
    ed = rd("EL_DIV")
    add([g.buffer(0.6 if t == "19" else 0.15) for g, t in zip(flat(ed.geometry), ed.EL_DIV_TY.astype(str))],
        ed.EL_DIV_TY.map(lambda t: "siepe" if str(t) == "19" else "recinzione"))
    muni = gpd.read_file(INTER / "base.gpkg", layer="municipality").union_all()
    add([muni.boundary.buffer(1.5)], ["confine"])
    lc = gpd.GeoDataFrame({"cls": [CLS[n] for _, n, _ in L], "tint": [t for *_, t in L]},
                          geometry=[g for g, _, _ in L], crs=CRS)
    lc = lc[lc.geometry.notna() & ~lc.geometry.is_empty].reset_index(drop=True)
    return lc


def terrain_points():
    P = []
    pq = rd("PT_QUO"); pq = pq[(pq.LIVELLO == 0) & ~pq.PT_QUO_SED.astype(str).isin(["03", "0302"])]
    P.append(coords_of(pq.geometry))
    cv = rd("CV_LIV"); cv = cv[cv.LIVELLO >= 0]
    P.append(coords_of([shapely.simplify(g, 1.0) for g in cv.geometry]))
    for l in ("BRK_LN", "SCARPT_SCARPT_SUP_L", "AATT", "EDIFC_CR_EDF_IS", "EDI_MIN_CR_EDF_IS", "SP_ACQ", "INVASO",
              "ALVEO_ALVEO_SUP_L", "AB_CDA_AB_CDA_SUP_L"):
        P.append(coords_of(rd(l).geometry))
    for l, col, keep in (("AC_VEI_AC_VEI_SUP_SR", "AC_VEI_SED", ["01"]), ("AR_STR_AR_STR_SUP_SR", "AR_STR_SED", ["01"]),
                         ("AC_PED_AC_PED_SUP_SR", "AC_PED_SED", ["01"]), ("AR_VMS_AR_VMS_SUP_SR", "AR_VMS_SED", ["04", "01"]),
                         ("EL_STR_EL_STR_TRA_SG", "EL_STR_SED", ["01"])):
        g = rd(l); P.append(coords_of(g[g[col].astype(str).isin(keep)].geometry))
    P = np.vstack(P)
    P = P[(P[:, 2] > 60) & (P[:, 2] < 700)]
    df = pd.DataFrame({"kx": np.round(P[:, 0] / 0.5).astype(np.int64), "ky": np.round(P[:, 1] / 0.5).astype(np.int64),
                       "x": P[:, 0], "y": P[:, 1], "z": P[:, 2]})
    df = df.groupby(["kx", "ky"]).agg(x=("x", "first"), y=("y", "first"), z=("z", "median")).reset_index(drop=True)
    return df[["x", "y", "z"]].to_numpy()


# --------------------------------------------------------------------------------------------- main
def main():
    muni = gpd.read_file(INTER / "base.gpkg", layer="municipality")
    mu = muni.union_all()
    bld = gpd.read_file(PROCESSED / "castiglione_buildings.gpkg", layer="buildings")

    print("terrain points…", flush=True)
    P = terrain_points()
    tri = Delaunay(P[:, :2])
    lin = LinearNDInterpolator(tri, P[:, 2])
    near = NearestNDInterpolator(P[:, :2], P[:, 2])
    print(f"  TIN points {len(P)}", flush=True)

    def tin(x, y):
        z = lin(x, y)
        m = np.isnan(z)
        if m.any():
            z[m] = near(x[m], y[m])
        return z

    # chunk grid
    x0b, y0b, x1b, y1b = mu.buffer(150).bounds
    cxs = range(int(np.floor(x0b / CH)), int(np.ceil(x1b / CH)))
    cys = range(int(np.floor(y0b / CH)), int(np.ceil(y1b / CH)))
    cen = bld.geometry.representative_point()
    bcount = pd.Series(list(zip(np.floor(cen.x / CH).astype(int), np.floor(cen.y / CH).astype(int)))).value_counts()
    mub = mu.buffer(150)
    chunks, grids = [], {}
    for cx in cxs:
        for cy in cys:
            x0, y0 = cx * CH, cy * CH
            if not box(x0, y0, x0 + CH, y0 + CH).intersects(mub):
                continue
            nb = int(bcount.get((cx, cy), 0))
            step, hi = (2.5, 2048) if nb >= 40 else (5.0, 1024) if nb >= 1 else (10.0, 512)
            n = int(CH / step) + 1
            xs = x0 + np.arange(n) * step
            ys = (y0 + CH) - np.arange(n) * step
            X, Y = np.meshgrid(xs, ys)
            H = tin(X.ravel(), Y.ravel()).reshape(n, n)
            cid = f"{cx}_{cy}"
            (MAP / "terrain" / f"{cid}.f32").write_bytes((H - OZ).astype("<f4").tobytes())
            grids[(cx, cy)] = (x0, y0 + CH, step, n, H)
            chunks.append({"id": cid, "cx": cx, "cy": cy, "e0": x0, "n0": y0, "size": CH, "n": n, "step": step,
                           "hi_px": hi, "buildings": nb,
                           "scene_x0": x0 - OX, "scene_z0": -(y0 + CH - OY)})
    print(f"  chunks {len(chunks)} (dense {sum(c['step']==2.5 for c in chunks)})", flush=True)

    def ground(E, N):
        E = np.asarray(E, float); N = np.asarray(N, float)
        out = np.full(len(E), np.nan)
        kx = np.floor(E / CH).astype(int); ky = np.floor(N / CH).astype(int)
        for key in set(zip(kx, ky)):
            if key not in grids:
                continue
            m = (kx == key[0]) & (ky == key[1])
            x0, y1, step, n, H = grids[key]
            fx = (E[m] - x0) / step; fy = (y1 - N[m]) / step
            j = np.clip(np.floor(fx).astype(int), 0, n - 2); i = np.clip(np.floor(fy).astype(int), 0, n - 2)
            tx = np.clip(fx - j, 0, 1); ty = np.clip(fy - i, 0, 1)
            out[m] = (H[i, j] * (1 - tx) * (1 - ty) + H[i, j + 1] * tx * (1 - ty) + H[i + 1, j] * (1 - tx) * ty
                      + H[i + 1, j + 1] * tx * ty)
        m = np.isnan(out)
        if m.any():
            out[m] = tin(E[m], N[m])
        return out

    # validation against LiDAR DTM samples (1 m, independent source)
    con = sqlite3.connect(INTER / "lidar_samples.sqlite")
    s = pd.read_sql("SELECT x, y, dtm FROM s WHERE dtm IS NOT NULL", con)
    dz = ground(s.x.values, s.y.values) - s.dtm.values
    val = {"n": int(len(dz)), "median_m": round(float(np.median(dz)), 2), "mad_m": round(float(np.median(np.abs(dz - np.median(dz)))), 2),
           "p05_m": round(float(np.quantile(dz, .05)), 2), "p95_m": round(float(np.quantile(dz, .95)), 2),
           "abs_gt_2m_pct": round(float((np.abs(dz) > 2).mean() * 100), 1)}
    print("  terrain vs LiDAR DTM:", val, flush=True)

    # ---------------------------------------------------------------- textures
    print("land cover…", flush=True)
    lc = build_landcover()
    print(f"  features {len(lc)}", flush=True)
    sidx = lc.sindex
    cls_of = np.r_[0, lc.cls.values].astype(np.int32)
    tint_of = np.r_[1.0, lc.tint.values].astype(np.float32)
    nat = np.zeros(len(PAL_ARR), bool); nat[list(NATURAL)] = True
    cv = rd("CV_LIV"); cv = cv[cv.LIVELLO >= 0]
    cv["g"] = flat(cv.geometry); cv_idx = cv.sindex
    lo_px = 256
    for c in chunks:
        b = (c["e0"], c["n0"], c["e0"] + CH, c["n0"] + CH)
        n = c["hi_px"]
        T = from_bounds(*b, n, n)
        idx = sorted(sidx.query(box(*b)))
        ids = rf.rasterize(((lc.geometry.iat[k], k + 1) for k in idx), out_shape=(n, n), transform=T, fill=0,
                           dtype="int32", all_touched=False) if idx else np.zeros((n, n), np.int32)
        cl = cls_of[ids]
        img = PAL_ARR[cl] * tint_of[ids][..., None]
        noise = RNG.normal(1.0, 0.03, (n, n)).astype(np.float32)
        img = np.where(nat[cl][..., None], img * noise[..., None], img)
        ci = cv_idx.query(box(*b))
        if len(ci):
            q = cv.CV_LIV_Q.values[ci]
            mask = rf.rasterize(((cv.g.iat[k], 2 if qq % 25 == 0 else 1) for k, qq in zip(ci, q)), out_shape=(n, n),
                                transform=T, fill=0, dtype="uint8", all_touched=True)
            f = np.where(mask == 2, 0.82, np.where(mask == 1, 0.92, 1.0)).astype(np.float32)
            img = np.where(nat[cl][..., None], img * f[..., None], img)
        im = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
        im.save(MAP / "tex" / f"{c['id']}_hi.jpg", quality=88)
        im.resize((lo_px, lo_px), Image.LANCZOS).save(MAP / "tex" / f"{c['id']}_lo.jpg", quality=85)
    # minimap mosaic
    cxm, cym = [c["cx"] for c in chunks], [c["cy"] for c in chunks]
    W, Hh = (max(cxm) - min(cxm) + 1), (max(cym) - min(cym) + 1)
    mm = Image.new("RGB", (W * lo_px, Hh * lo_px), PAL["terreno"])
    for c in chunks:
        mm.paste(Image.open(MAP / "tex" / f"{c['id']}_lo.jpg"), ((c["cx"] - min(cxm)) * lo_px, (max(cym) - c["cy"]) * lo_px))
    scale = 1400 / mm.width
    mm.resize((1400, int(mm.height * scale)), Image.LANCZOS).save(MAP / "minimap.jpg", quality=88)
    mini = {"file": "minimap.jpg", "e0": min(cxm) * CH, "n0": min(cym) * CH, "e1": (max(cxm) + 1) * CH, "n1": (max(cym) + 1) * CH}

    # ---------------------------------------------------------------- trees
    print("trees…", flush=True)
    obstacles = []
    for l in ("EDIFC_CR_EDF_ME", "EDI_MIN_CR_EDF_ME", "AC_VEI", "AC_PED", "AR_STR", "SP_ACQ", "INVASO"):
        obstacles += [g for g in flat(rd(l).geometry) if g is not None and not g.is_empty]
    obstacles += [g.buffer(0.5) for g in bld.geometry]
    otree = shapely.STRtree(obstacles)
    T_ = []  # (E, N, height, crown_r, type)  type: 0 broadleaf 1 conifer 2 olive 3 shrub 4 fruit

    def scatter(poly, spacing, jitter):
        if poly is None or poly.is_empty:
            return np.empty((0, 2))
        x0, y0, x1, y1 = poly.bounds
        xs = np.arange(x0 + spacing / 2, x1, spacing); ys = np.arange(y0 + spacing / 2, y1, spacing)
        if not len(xs) or not len(ys):
            return np.empty((0, 2))
        X, Y = np.meshgrid(xs, ys)
        Pp = np.c_[X.ravel(), Y.ravel()] + RNG.uniform(-jitter, jitter, (X.size, 2))
        return Pp[shapely.contains_xy(poly, Pp[:, 0], Pp[:, 1])]

    def put(Pp, ttype, hmin, hmax, rfac):
        h = RNG.uniform(hmin, hmax, len(Pp))
        T_.append(np.c_[Pp, h, h * rfac * RNG.uniform(0.8, 1.2, len(Pp)), np.full(len(Pp), ttype)])

    bo = rd("BOSCO")
    for g, t in zip(flat(bo.geometry), bo.BOSCO_TY.astype(str)):
        if t.startswith("01"): put(scatter(g, 9.0, 3.5), 1, 10, 18, 0.28)
        elif t.startswith("04"): put(scatter(g, 7.0, 3.0), 3, 1.5, 3.5, 0.6)
        else: put(scatter(g, 9.0, 3.5), 0, 8, 15, 0.38)
    agr = rd("CL_AGR_CL_AGR_SUP").merge(tab("CL_AGR", ["CLASSID", "CL_AGR_TY"]), left_on="CLASSREF", right_on="CLASSID", how="left")
    for g, t in zip(flat(agr.geometry), agr.CL_AGR_TY.astype(str)):
        if t == "04": put(scatter(g.buffer(-1.5), 7.0, 0.4), 2, 3.5, 5.0, 0.55)
        elif t in ("02", "03"): put(scatter(g.buffer(-1.5), 5.5, 0.3), 4, 3.0, 4.5, 0.45)
    vr = rd("AR_VRD_AR_VRD_SUP").merge(tab("AR_VRD", ["CLASSID", "AR_VRD_TY"]), left_on="CLASSREF", right_on="CLASSID", how="left")
    for g, t in zip(flat(vr.geometry), vr.AR_VRD_TY.astype(str)):
        if t.startswith("03"): put(scatter(g, 7.0, 2.5), 0, 7, 13, 0.38)
        elif t.startswith("01"): put(scatter(g, 14.0, 5.0), 0, 4, 9, 0.4)
    al = rd("ALBERO")
    put(np.array([[p.x, p.y] for p in al.geometry]), 0, 6, 12, 0.4)
    fa = rd("FIL_AL")
    for g in flat(fa.geometry):
        d = np.arange(3.0, g.length, 7.0)
        if len(d): put(np.array([g.interpolate(x).coords[0] for x in d]), 0, 8, 12, 0.35)
    TT = np.vstack(T_)
    hit = otree.query(shapely.points(TT[:, :2]), predicate="intersects")
    keep = np.ones(len(TT), bool); keep[np.unique(hit[0])] = False
    keep &= shapely.contains_xy(mub, TT[:, 0], TT[:, 1])
    TT = TT[keep]
    gz = ground(TT[:, 0], TT[:, 1])
    trees = np.c_[TT[:, 0] - OX, gz - OZ, -(TT[:, 1] - OY), TT[:, 2], TT[:, 3], TT[:, 4]].astype("<f4")
    (MAP / "trees.bin").write_bytes(trees.tobytes())
    tcount = {int(k): int(v) for k, v in zip(*np.unique(TT[:, 4], return_counts=True))}
    print("  trees", len(trees), tcount, flush=True)

    # ---------------------------------------------------------------- structures (3D)
    print("structures…", flush=True)
    cats = {}

    def ribbon(cat, line, h_top, thick, color, top_abs=None):
        c = np.asarray(line.coords)
        if len(c) < 2:
            return
        E, N = c[:, 0], c[:, 1]
        g = ground(E, N)
        zt = g + h_top if top_abs is None else np.maximum(top_abs, g) + h_top
        zb = np.minimum(g, zt - h_top) - 0.6
        V, F = [], []
        for k in range(len(c) - 1):
            p0, p1 = np.array([E[k], N[k]]), np.array([E[k + 1], N[k + 1]])
            d = p1 - p0; L_ = np.hypot(*d)
            if L_ < 0.05:
                continue
            nrm = np.array([-d[1], d[0]]) / L_ * thick / 2
            q = [p0 + nrm, p1 + nrm, p1 - nrm, p0 - nrm]
            zbs = [zb[k], zb[k + 1], zb[k + 1], zb[k]]; zts = [zt[k], zt[k + 1], zt[k + 1], zt[k]]
            base = len(V)
            for (x, y), z in zip(q, zbs): V.append((x - OX, z - OZ, -(y - OY)))
            for (x, y), z in zip(q, zts): V.append((x - OX, z - OZ, -(y - OY)))
            for a, b2, cc in ((0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7), (4, 5, 6), (4, 6, 7)):
                F.append((base + a, base + b2, base + cc))
        if V:
            cats.setdefault(cat, {"V": [], "F": [], "color": color})
            d = cats[cat]; off = sum(len(v) for v in d["V"])
            d["V"].append(np.array(V)); d["F"].append(np.array(F) + off)

    ms = rd("MU_SOS_MSOS_SUP_L")
    for g in ms.geometry:
        if g is None: continue
        c = np.asarray(g.coords)
        ribbon("muri_sostegno", LineString(c[:, :2]), 0.9, 0.45, (150, 140, 128), top_abs=c[:, 2])
    md = rd("MU_DIV_MU_DIV_SUP_L").merge(tab("MU_DIV", ["CLASSID", "MU_DIV_TY"]), left_on="CLASSREF", right_on="CLASSID", how="left")
    for g, t in zip(flat(md.geometry), md.MU_DIV_TY.astype(str)):
        h, th = {"0201": (2.0, 0.45), "0202": (1.1, 0.6), "06": (4.5, 0.9), "01": (6.0, 1.2)}.get(t, (1.8, 0.45))
        for p in getattr(g, "geoms", [g]):
            ribbon("mura_storiche" if t in ("06", "01") else "muri", p, h, th, (170, 150, 120) if t in ("06", "01") else (160, 150, 138))
    ed = rd("EL_DIV")
    for g, t in zip(flat(ed.geometry), ed.EL_DIV_TY.astype(str)):
        for p in getattr(g, "geoms", [g]):
            if t == "19": ribbon("siepi", p, 1.6, 0.8, (60, 104, 52))
            else: ribbon("recinzioni", p, 1.4 if t == "13" else 1.6, 0.06, (80, 82, 84))
    m07 = importlib.import_module("07_mesh")
    pnt = rd("PONTE")
    bm = []
    for g in pnt.geometry:
        z = coords_of([g])[:, 2]
        for p in getattr(shapely.force_2d(g), "geoms", [shapely.force_2d(g)]):
            q = Polygon(np.asarray(p.exterior.coords) - [OX, OY])
            m = m07.prism(q, float(np.median(z)) - 1.2 - OZ, float(np.median(z)) - OZ)
            bm.append(m)
    pal = rd("PALO")
    E = np.array([p.x for p in pal.geometry]); N = np.array([p.y for p in pal.geometry]); gz = ground(E, N)
    poles = [trimesh.creation.cylinder(radius=0.18, height=10, sections=6) for _ in range(len(E))]
    for m, e, nn, z in zip(poles, E, N, gz):
        m.apply_translation((e - OX, nn - OY, z - OZ + 5.0))
    scene = trimesh.Scene()
    for cat, d in cats.items():
        m = trimesh.Trimesh(np.vstack(d["V"]), np.vstack(d["F"]), process=False)
        m.visual.face_colors = list(d["color"]) + [255]
        scene.add_geometry(m, node_name=cat, geom_name=cat)
    YUP = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], float)
    if bm:
        m = trimesh.util.concatenate(bm); m.visual.face_colors = [120, 120, 124, 255]
        m.apply_transform(YUP); scene.add_geometry(m, node_name="ponti", geom_name="ponti")
    if poles:
        m = trimesh.util.concatenate(poles); m.visual.face_colors = [90, 80, 70, 255]
        m.apply_transform(YUP); scene.add_geometry(m, node_name="pali", geom_name="pali")
    scene.export(MAP / "structures.glb", include_normals=True)
    print("  ", {k: sum(len(f) for f in d["F"]) for k, d in cats.items()}, "bridges", len(bm), "poles", len(poles), flush=True)

    # ---------------------------------------------------------------- labels & places
    print("labels…", flush=True)
    pbf = RAW / "osm" / "centro-latest.osm.pbf"
    bb = tuple(muni.to_crs(4326).total_bounds)
    hw = pyogrio.read_dataframe(pbf, layer="lines", bbox=bb, columns=["name", "highway"])
    hw = hw[hw.highway.notna() & hw["name"].notna()].set_crs(4326, allow_override=True).to_crs(CRS)
    hw = hw[hw.intersects(mub)]
    labels = []
    for name, grp in hw.groupby("name"):
        geom = shapely.line_merge(shapely.unary_union(grp.geometry.values))
        parts = sorted(getattr(geom, "geoms", [geom]), key=lambda g: -g.length)
        for g in parts[:3]:
            if g.length < 30:
                continue
            for f in ([0.5] if g.length < 700 else np.arange(250, g.length, 600) / g.length):
                p = g.interpolate(f, normalized=True)
                if not mu.buffer(50).contains(p):
                    continue
                a = g.interpolate(max(f * g.length - 5, 0)); b2 = g.interpolate(min(f * g.length + 5, g.length))
                z = float(ground([p.x], [p.y])[0])
                labels.append({"name": name, "x": p.x - OX, "y": z - OZ, "z": -(p.y - OY),
                               "angle": float(np.degrees(np.arctan2(b2.y - a.y, b2.x - a.x))),
                               "kind": "piazza" if re.match(r"(?i)piazz", name) else "strada"})

    places = []

    def place(name, cat, E, N, src):
        z = float(ground([E], [N])[0])
        places.append({"name": name, "category": cat, "x": E - OX, "y": z - OZ, "z": -(N - OY), "e": round(E, 1), "n": round(N, 1), "source": src})

    fx, fy = O["focus_gltf"][0] + OX, -O["focus_gltf"][2] + OY
    place("Centro storico", "luogo", fx, fy, "derived (densest building cluster)")
    sa = rd("SED_AMM").geometry.iloc[0]; place("Municipio (sede amministrativa)", "edificio pubblico", sa.x, sa.y, "DBGT SED_AMM")
    for r in bld[bld.nome.notna()].drop_duplicates("nome").itertuples():
        c = r.geometry.representative_point(); place(r.nome, "edificio", c.x, c.y, "DBGT EDIFC_NOME")
    pts = pyogrio.read_dataframe(pbf, layer="points", bbox=bb, columns=["name", "other_tags"])
    pts = pts[pts["name"].notna()].set_crs(4326, allow_override=True).to_crs(CRS)
    pts = pts[pts.within(mu)]
    for r in pts.itertuples():
        t = r.other_tags or ""
        cat = "località" if '"place"' in t else "museo" if "museum" in t else "punto di interesse"
        place(r.name, cat, r.geometry.x, r.geometry.y, "OSM")
    mp = pyogrio.read_dataframe(pbf, layer="multipolygons", bbox=bb, columns=["name", "amenity", "boundary", "admin_level"])
    mp = mp[mp["name"].notna() & mp.amenity.notna()].set_crs(4326, allow_override=True).to_crs(CRS)
    for r in mp[mp.within(mu)].itertuples():
        c = r.geometry.representative_point()
        cat = {"place_of_worship": "chiesa", "townhall": "edificio pubblico"}.get(r.amenity, r.amenity)
        place(r.name, cat, c.x, c.y, "OSM")
    # Named squares come from 10_streets.py (DBGT network + ANNCSU); see streets_index.json
    at = rd("ATTR_SP"); at = at[at.ATTR_SP_TY.astype(str).str.startswith("02")]
    for i, g in enumerate(at.geometry):
        c = shapely.force_2d(g).representative_point(); place(f"Campo sportivo {i+1}", "sport", c.x, c.y, "DBGT ATTR_SP")
    for i, g in enumerate(rd("PONTE").geometry):
        c = shapely.force_2d(g).representative_point()
        if mu.contains(c): place(f"Ponte {i+1}", "infrastruttura", c.x, c.y, "DBGT PONTE")
    order = ["luogo", "edificio pubblico", "chiesa", "piazza", "museo", "punto di interesse", "località", "edificio", "sport", "infrastruttura"]
    places.sort(key=lambda p: (order.index(p["category"]) if p["category"] in order else 99, p["name"]))
    (MAP / "places.json").write_text(json.dumps(places, ensure_ascii=False, indent=1))

    stats = {"tin_points": int(len(P)), "terrain_validation_vs_lidar_dtm": val, "trees": int(len(trees)), "trees_by_type": tcount,
             "landcover_features": int(len(lc)), "places": len(places),
             "landcover_area_m2": {k: round(float(lc[lc.cls == v].area.sum()), 0) for k, v in CLS.items() if (lc.cls == v).any()}}
    manifest = {"crs": CRS, "origin": {"x": OX, "y": OY, "z": OZ}, "chunk_size": CH, "chunks": chunks, "minimap": mini,
                "focus": O["focus_gltf"], "palette": {k: "#%02x%02x%02x" % v for k, v in PAL.items()}, "stats": stats}
    (MAP / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
    print(json.dumps(stats, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
