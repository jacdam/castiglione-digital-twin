"""15 — Clean stylised ground textures (no photo), drawing only what is known or detected.

Rendering per chunk (hi 2048/1024/512 px, lo 256 px):
  * DBGT land-cover classes (same rasterisation as 09_map) with procedural texture:
      asphalt = fine grain noise + darker wheel tracks; cobbles/pavers in pedestrian & piazza areas; gravel
      speckle on unpaved; grass/field noise; vineyard rows; wood canopy mottling
  * Carriageway edge lines (inset 0.3 m, white, only on roads wider than ~5 m) + kerb shadow along road borders
  * Detected road markings (lines, stall lines) and zebra crossings from 14_detect.py, painted crisp white
  * Detected vegetation canopy from the photo is NOT painted here — it becomes 3D trees/shrubs (16_vegetation)
Outputs: outputs/map/tex/<id>_clean_hi.jpg / _clean_lo.jpg ; minimap_clean.jpg. Photo textures stay available.
"""
import sys, json, importlib, warnings
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, geopandas as gpd, shapely
import rasterio.features as rf
from rasterio.transform import from_bounds
from scipy import ndimage as ndi
from PIL import Image, ImageFilter
warnings.filterwarnings("ignore")

M09 = importlib.import_module("09_map")
MAP = OUTPUTS / "map"
RNG = np.random.default_rng(3)
C = M09.CLS


def noise(n, scale, amp):
    small = RNG.normal(0, 1, (max(2, n // scale), max(2, n // scale))).astype(np.float32)
    big = np.asarray(Image.fromarray(small).resize((n, n), Image.BICUBIC), np.float32)
    return big * amp


def street_dir(st, S, p):
    s = st.geometry.iloc[S.nearest(p)]; d = s.project(p)
    a0, a1 = s.interpolate(max(d - 3, 0)), s.interpolate(d + 3)
    w = np.array([a1.x - a0.x, a1.y - a0.y]); return w / (np.linalg.norm(w) + 1e-9), s.distance(p)


def filter_crossings(x):
    """Zebra stripes are parallel to the traffic direction: keep groups aligned with the street axis (|cos|>0.8),
    centred within 6 m of it. Rebuilt as a clean crossing 3 m deep across the full carriageway width."""
    if not len(x):
        return x
    st = gpd.read_file(PROCESSED / "castiglione_streets.gpkg", layer="streets"); S = shapely.STRtree(list(st.geometry))
    keep = []
    for g, a in zip(x.geometry, x.bar_angle_deg):
        w, d = street_dir(st, S, g.centroid); t = np.radians(a)
        keep.append(abs(w @ [np.cos(t), np.sin(t)]) > 0.8 and d < 6)
    return x[np.array(keep, bool)]


def filter_marks(m):
    """Keep plausible paint only: thin lines parallel to the street axis (centre/edge/dashes, >= 1.5 m) on roads,
    and stall-like lines (>= 1.8 m) in parking areas. Short isolated bright blobs are treated as noise."""
    if not len(m):
        return m
    st = gpd.read_file(PROCESSED / "castiglione_streets.gpkg", layer="streets")
    cen = m.geometry.centroid
    j = gpd.sjoin_nearest(gpd.GeoDataFrame(geometry=cen, crs=CRS), st[["geometry"]], distance_col="d")
    j = j[~j.index.duplicated()]
    keep = []
    for i, g in m.geometry.items():
        L = g.length; ctx = m.context.loc[i]; w = m.width_m.loc[i]
        if ctx == "parcheggio":
            keep.append(L >= 1.8 and w <= 0.45); continue
        if i not in j.index or L < 1.5 or w > 0.4:
            keep.append(False); continue
        s = st.geometry.iloc[j.index_right.loc[i]]; p = s.project(cen.loc[i])
        a0, a1 = s.interpolate(max(p - 2, 0)), s.interpolate(p + 2)
        u = np.array([a1.x - a0.x, a1.y - a0.y]); c = np.asarray(g.coords); v = c[-1] - c[0]
        keep.append(abs(u @ v) / (np.linalg.norm(u) * np.linalg.norm(v) + 1e-9) > 0.85 and j.d.loc[i] < 6)
    return m[np.array(keep, bool)]


def main():
    M = json.loads((MAP / "manifest.json").read_text())
    lc = M09.build_landcover()
    sidx = lc.sindex
    cls_of = np.r_[0, lc.cls.values].astype(np.int32)
    det = PROCESSED / "ortho_detections.gpkg"
    marks = gpd.read_file(det, layer="road_markings") if det.exists() else gpd.GeoDataFrame(geometry=[], crs=CRS)
    marks = filter_marks(marks)
    cross = gpd.read_file(det, layer="crossings") if det.exists() else gpd.GeoDataFrame(geometry=[], crs=CRS)
    cross = filter_crossings(cross)
    painted = gpd.read_file(PROCESSED / "paint_overlays.gpkg", layer="paint") if (PROCESSED / "paint_overlays.gpkg").exists() else None
    roads = gpd.read_file(DBGT_DIR / "AC_VEI_AC_VEI_SUP_SR.shp")
    roads = roads[roads.AC_VEI_ZON.astype(str).isin(["01", "0101", "0105", "0205", "0206"]) & (roads.AC_VEI_SED.astype(str) == "01")]
    roads["g"] = [shapely.force_2d(g) for g in roads.geometry]
    road_u = shapely.union_all(roads.g.values)
    asph = [C[k] for k in ("strada_asfaltata", "area_stradale", "parcheggio", "pertinenza")]
    stone = [C[k] for k in ("piazza", "pedonale", "marciapiede", "gradinata", "area_antropizzata", "spazio_interno")]
    gravel = [C[k] for k in ("strada_sterrata", "pertinenza_sterrata", "sterrato", "sentiero")]
    grass = [C[k] for k in ("giardino", "prato", "aiuola", "prato_agricolo", "pascolo", "incolto", "campo_sportivo")]
    woods = [C[k] for k in ("bosco_conifere", "bosco_latifoglie", "bosco_altro", "arbusteto", "area_alberata")]
    for c in M["chunks"]:
        b = (c["e0"], c["n0"], c["e0"] + 500, c["n0"] + 500)
        n = c["hi_px"]; px = 500 / n
        T = from_bounds(*b, n, n)
        idx = sorted(sidx.query(shapely.box(*b)))
        ids = rf.rasterize(((lc.geometry.iat[k], k + 1) for k in idx), out_shape=(n, n), transform=T, fill=0, dtype="int32") if idx else np.zeros((n, n), np.int32)
        cl = cls_of[ids]
        img = M09.PAL_ARR[cl].copy()
        f = np.ones((n, n), np.float32)
        isin = lambda L: np.isin(cl, L)
        # procedural surfaces (amplitudes in relative brightness)
        f += np.where(isin(asph), noise(n, 2, 0.035) + noise(n, max(2, int(6 / px)), 0.03), 0)
        if px <= 0.5:
            yy, xx = np.mgrid[0:n, 0:n]
            cob = ((np.sin(xx * px * 2 * np.pi / 0.35) * np.sin(yy * px * 2 * np.pi / 0.35)) > 0).astype(np.float32)
            f += np.where(isin(stone), (cob - 0.5) * 0.07 + noise(n, 2, 0.03), 0)
        f += np.where(isin(gravel), noise(n, 1, 0.07), 0)
        f += np.where(isin(grass), noise(n, max(2, int(1.5 / px)), 0.05) + noise(n, max(2, int(12 / px)), 0.05), 0)
        f += np.where(isin(woods), noise(n, max(2, int(3 / px)), 0.12), 0)
        img *= f[..., None]
        # kerb shadow: darken 0.4 m band inside the road edge
        sub = shapely.intersection(road_u, shapely.box(*b).buffer(5))
        if not sub.is_empty:
            edge = shapely.difference(sub, sub.buffer(-0.4))
            em = rf.rasterize([(edge, 1)], out_shape=(n, n), transform=T, fill=0, all_touched=True).astype(bool)
            img[em] *= 0.82
            # edge lines on wider roads: inset 0.35 m, 0.12 m wide
            wide = sub.buffer(-2.5).buffer(2.5)
            if not wide.is_empty:
                line = shapely.difference(wide.buffer(-0.35), wide.buffer(-0.47))
                lm = rf.rasterize([(line, 1)], out_shape=(n, n), transform=T, fill=0, all_touched=True).astype(bool)
                img[lm] = img[lm] * 0.2 + np.array([236, 236, 228]) * 0.8
        # detected paint
        box = shapely.box(*b)
        mk = [g.buffer(max(w, 0.12) / 2, cap_style=2) for g, w in zip(marks.geometry, marks.width_m) if g.intersects(box)] if len(marks) else []
        cr = []
        for g, ang in zip(cross.geometry, cross.bar_angle_deg) if len(cross) else []:
            if not g.intersects(box): continue
            # clean zebra: 3 m deep band across the carriageway, bars 0.5 m wide every 1.0 m, parallel to traffic
            th = np.radians(ang); u = np.array([np.cos(th), np.sin(th)]); v = np.array([-u[1], u[0]])
            ctr = np.array(g.centroid.coords[0])
            band = shapely.LineString([ctr - v * 15, ctr + v * 15]).buffer(1.5, cap_style=2).intersection(road_u.buffer(-0.3))
            for o in np.arange(-15, 15, 1.0):
                p = ctr + v * o
                cr.append(shapely.LineString([p - u * 1.5, p + u * 1.5]).buffer(0.25, cap_style=2).intersection(band))
        pp = [g.buffer(w / 2, cap_style=2) for g, w in zip(painted.geometry, painted.width_m) if g.intersects(box)] if painted is not None else []
        paint = [x for x in mk + cr + pp if not x.is_empty]
        if paint:
            pm = rf.rasterize(((x, 1) for x in paint), out_shape=(n, n), transform=T, fill=0, all_touched=px <= 0.3).astype(bool)
            img[pm] = img[pm] * 0.15 + np.array([240, 240, 234]) * 0.85
        im = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
        im.save(MAP / "tex" / f"{c['id']}_clean_hi.jpg", quality=88)
        im.resize((256, 256), Image.LANCZOS).save(MAP / "tex" / f"{c['id']}_clean_lo.jpg", quality=85)
    cxm, cym = [c["cx"] for c in M["chunks"]], [c["cy"] for c in M["chunks"]]
    mm = Image.new("RGB", ((max(cxm) - min(cxm) + 1) * 256, (max(cym) - min(cym) + 1) * 256), (204, 199, 160))
    for c in M["chunks"]:
        mm.paste(Image.open(MAP / "tex" / f"{c['id']}_clean_lo.jpg"), ((c["cx"] - min(cxm)) * 256, (max(cym) - c["cy"]) * 256))
    mm.resize((1400, int(mm.height * 1400 / mm.width)), Image.LANCZOS).save(MAP / "minimap_clean.jpg", quality=88)
    print("clean textures:", len(M["chunks"]), "chunks; markings", len(marks), "crossings", len(cross))


if __name__ == "__main__":
    main()
