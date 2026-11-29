"""14 — Detect features in the AGEA 2023 orthophoto (25 cm) and turn them into vector/3D elements.

Detectors (classic image analysis, no ML download; thresholds tuned on this survey, results are candidates):
  * Vegetation outside DBGT green areas: excess-green index (2G-R-B) & not on buildings -> canopy blobs.
    Each blob becomes trees (one per ~4 m of equivalent diameter, crown radius from blob size) or shrubs (< 6 m²).
  * Road markings on DBGT carriageway/parking polygons: pixels much brighter than the local road median
    (> +45 lum, low saturation), cleaned morphologically. Classified by shape:
       - zebra crossing: >= 3 parallel bars ~0.5 m wide, 2.5–5 m long, 0.5–1 m gaps
       - lines: thin elongated components (centre/edge lines, stall lines, stop lines) -> polylines
  * Cars on paved areas (roads, parking, yards): compact blobs 3.4–5.6 m x 1.5–2.3 m that differ strongly from the
    local pavement (colour distance or very dark/bright), area 5–13 m², not vegetation, not on buildings.
    Orientation from the blob's principal axis. Ambiguous candidates are kept (user preference: better one more car).
Outputs (data/processed/ortho_detections.gpkg): veg_blobs, road_markings, crossings, cars; plus
outputs/map/detections.json for the viewer.
"""
import sys, json, warnings
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, pandas as pd, geopandas as gpd, rasterio, shapely, shapely.geometry
import rasterio.features as rf
from scipy import ndimage as ndi
from skimage import measure, morphology
import terrain_sampler as TS
warnings.filterwarnings("ignore")

D = DBGT_DIR
ORTHO = RAW / "ortho" / "agea2023"
O = json.loads((OUTPUTS / "origin.json").read_text())
OX, OY, OZ = O["origin_x"], O["origin_y"], O["origin_z"]


def layer(names, where=None):
    gs = []
    for n in names:
        g = gpd.read_file(D / f"{n}.shp")
        if where:
            g = g[where(g)]
        gs += [shapely.force_2d(x) for x in g.geometry if x is not None]
    return gs


def burn(geoms, shape, T):
    if not geoms:
        return np.zeros(shape, bool)
    return rf.rasterize(((g, 1) for g in geoms), out_shape=shape, transform=T, fill=0).astype(bool)


def bg_median(x, size):
    """Local median background, computed on a 4x downsampled image and upsampled (≈ 60x faster)."""
    h, w = x.shape
    small = x[: h - h % 4, : w - w % 4].reshape(h // 4, 4, w // 4, 4).mean((1, 3))
    m = ndi.median_filter(small, size=max(3, size // 4))
    up = np.repeat(np.repeat(m, 4, 0), 4, 1)
    out = np.empty_like(x); out[: up.shape[0], : up.shape[1]] = up
    out[up.shape[0]:, :] = out[up.shape[0] - 1: up.shape[0], :]; out[:, up.shape[1]:] = out[:, up.shape[1] - 1: up.shape[1]]
    return out


def main():
    green_g = layer(["AR_VRD_AR_VRD_SUP", "BOSCO", "CL_AGR_CL_AGR_SUP", "PS_INC"])
    bld_g = layer(["EDIFC_CR_EDF_ME", "EDI_MIN_CR_EDF_ME"])
    car_g = layer(["AC_VEI_AC_VEI_SUP_SR"], lambda g: g.AC_VEI_SED.astype(str) == "01")
    road_g = layer(["AC_VEI_AC_VEI_SUP_SR"], lambda g: g.AC_VEI_ZON.astype(str).isin(["01", "0101", "0105", "0205", "0204", "0206"]))
    park_g = layer(["AC_VEI_AC_VEI_SUP_SR"], lambda g: g.AC_VEI_ZON.astype(str).isin(["0301", "0307"]))
    other_paved = layer(["AR_STR_AR_STR_SUP_SR", "AATT", "AC_PED_AC_PED_SUP_SR"])
    trees_existing = gpd.read_file(D / "ALBERO.shp")

    VEG, MARK, CROSS, CARS = [], [], [], []
    files = sorted(ORTHO.glob("*.tif"))
    for k, f in enumerate(files):
        with rasterio.open(f) as r:
            if r.width < 2000:
                continue  # 1 m chunks: too coarse for detection
            a = r.read([1, 2, 3]).astype(np.float32); T = r.transform; shape = a.shape[1:]; b = r.bounds
        box = shapely.box(*b)
        sub = lambda gs: [g for g in gs if g.intersects(box)]
        R, G, B = a; lum = a.mean(0); sat = a.max(0) - a.min(0)
        bld = burn(sub(bld_g), shape, T)
        bld_d = ndi.binary_dilation(bld, iterations=2)
        green = burn(sub(green_g), shape, T)
        road = burn(sub(road_g), shape, T)
        parkm = burn(sub(park_g), shape, T)
        paved = burn(sub(car_g), shape, T) | burn(sub(other_paved), shape, T)

        # ---------------- vegetation not already represented by DBGT green areas
        exg = 2 * G - R - B
        veg = (exg > 18) & (G > 55) & ~bld_d
        veg = morphology.binary_opening(veg, morphology.disk(2))
        veg = morphology.remove_small_objects(veg, 24)  # >= 1.5 m²
        new_veg = veg & ~green
        for geom, _ in rf.shapes(new_veg.astype(np.uint8), mask=new_veg, transform=T, connectivity=8):
            pg = shapely.geometry.shape(geom).simplify(0.3)
            if pg.area < 1.5:
                continue
            c = pg.representative_point()
            i_, j_ = ~T * (c.x, c.y)
            ctx = "paved" if paved[min(int(j_), shape[0] - 1), min(int(i_), shape[1] - 1)] else "unmapped"
            VEG.append((pg, pg.area, ctx))

        # ---------------- road markings (white paint): native 20 cm image, white top-hat (bright & thinner than ~1.4 m)
        f20 = RAW / "ortho" / "agea2023_20cm" / f.name
        if f20.exists():
            with rasterio.open(f20) as r2:
                a2 = r2.read([1, 2, 3]).astype(np.float32); T2 = r2.transform; sh2 = a2.shape[1:]
            px2 = 0.2
            lum2 = a2.mean(0); sat2 = a2.max(0) - a2.min(0)
            road2 = burn(sub(road_g), sh2, T2) | burn(sub(park_g), sh2, T2)
            park2 = burn(sub(park_g), sh2, T2)
            road2 &= ~ndi.binary_dilation(burn(sub(bld_g), sh2, T2), iterations=3)
            road2 = morphology.binary_erosion(road2, morphology.disk(2))
            th = morphology.white_tophat(lum2.astype(np.uint8), morphology.disk(3)).astype(np.float32)
            paint = road2 & (th > 18) & (sat2 < 40) & (lum2 > 110)
            paint = morphology.remove_small_objects(paint, 6)
            bars = []
            for rp in measure.regionprops(measure.label(paint)):
                L = rp.major_axis_length * px2; W = max(rp.minor_axis_length * px2, 0.1)
                if L < 0.9 or W > 0.8 or rp.eccentricity < 0.9:
                    continue
                cy, cx = rp.centroid; x, y = T2 * (cx + 0.5, cy + 0.5)
                th_ = np.pi / 2 - rp.orientation
                u = np.array([np.cos(th_), np.sin(th_)])
                bars.append({"x": x, "y": y, "L": L, "W": W, "th": th_,
                             "geom": shapely.LineString([np.array([x, y]) - u * L / 2, np.array([x, y]) + u * L / 2]),
                             "park": bool(park2[int(cy), int(cx)])})
            used = set()
            if bars:
                P = np.array([[bb["x"], bb["y"]] for bb in bars]); tree = shapely.STRtree([shapely.Point(p) for p in P])
                for i, bb in enumerate(bars):
                    if i in used or not (1.8 <= bb["L"] <= 6 and 0.25 <= bb["W"] <= 0.8):
                        continue
                    near = tree.query(shapely.Point(bb["x"], bb["y"]).buffer(5))
                    grp = [j for j in near if j not in used and 1.8 <= bars[j]["L"] <= 6 and 0.25 <= bars[j]["W"] <= 0.8
                           and abs(np.sin(bars[j]["th"] - bb["th"])) < 0.2]
                    if len(grp) >= 3:
                        hull = shapely.union_all([bars[j]["geom"].buffer(bars[j]["W"] / 2, cap_style=2) for j in grp]).convex_hull
                        CROSS.append((hull, bb["th"], len(grp))); used.update(grp)
            for i, bb in enumerate(bars):
                if i not in used and bb["W"] <= 0.45:
                    MARK.append((bb["geom"], bb["W"], "parcheggio" if bb["park"] else "strada"))

        # ---------------- cars on paved surfaces
        pv = (paved | road | parkm) & ~bld_d
        if pv.sum() > 1000:
            med = np.stack([bg_median(c, 41) for c in a])
            dist = np.sqrt(((a - med) ** 2).sum(0))
            cand = pv & ~veg & ((dist > 42) | (lum < 55) | (lum > 215))
            cand = morphology.binary_closing(cand, morphology.disk(2))
            cand = morphology.binary_opening(cand, morphology.disk(1))
            lab = measure.label(cand)
            for rp in measure.regionprops(lab, intensity_image=np.moveaxis(a, 0, -1)):
                area = rp.area * 0.0625
                if not (5.0 <= area <= 13.5):
                    continue
                L = rp.major_axis_length * 0.25; W = rp.minor_axis_length * 0.25
                if not (3.3 <= L <= 5.8 and 1.4 <= W <= 2.5) or rp.solidity < 0.78:
                    continue
                cy, cx = rp.centroid; x, y = T * (cx + 0.5, cy + 0.5)
                th = np.pi / 2 - rp.orientation
                col = rp.intensity_mean[:3] if hasattr(rp, "intensity_mean") else rp.mean_intensity[:3]
                score = min(1.0, (rp.solidity - 0.7) * 2 + (1 - abs(L / W - 2.3) / 2.3) * 0.5)
                CARS.append((x, y, float(np.degrees(th)), L, W, *[float(c) for c in col], float(score),
                             "parcheggio" if parkm[int(cy), int(cx)] else "strada" if road[int(cy), int(cx)] else "area pavimentata"))
        print(f"  {k+1}/{len(files)} {f.stem}: veg {len(VEG)} marks {len(MARK)} crossings {len(CROSS)} cars {len(CARS)}", flush=True)

    out = PROCESSED / "ortho_detections.gpkg"
    vg = gpd.GeoDataFrame(pd.DataFrame([(a_, c_) for _, a_, c_ in VEG], columns=["area_m2", "context"]),
                          geometry=[g for g, *_ in VEG], crs=CRS)
    # drop canopy blobs that are already a DBGT single tree (ALBERO within 3 m)
    if len(vg) and len(trees_existing):
        small = vg.area_m2 < 40
        d = gpd.sjoin(vg[small], trees_existing[["geometry"]].assign(geometry=trees_existing.buffer(3)), predicate="intersects")
        vg = vg.drop(index=d.index.unique())
    vg.to_file(out, layer="veg_blobs", driver="GPKG")
    mk = gpd.GeoDataFrame(pd.DataFrame([(w, c) for _, w, c in MARK], columns=["width_m", "context"]), geometry=[g for g, *_ in MARK], crs=CRS)
    mk.to_file(out, layer="road_markings", driver="GPKG")
    cr = gpd.GeoDataFrame(pd.DataFrame([(np.degrees(t), n) for _, t, n in CROSS], columns=["bar_angle_deg", "n_bars"]), geometry=[g for g, *_ in CROSS], crs=CRS)
    cr.to_file(out, layer="crossings", driver="GPKG")
    cars = gpd.GeoDataFrame(pd.DataFrame(CARS, columns=["x", "y", "angle_deg", "length_m", "width_m", "r", "g", "b", "score", "context"]),
                            geometry=gpd.points_from_xy([c[0] for c in CARS], [c[1] for c in CARS]), crs=CRS)
    # de-duplicate across chunk borders
    if len(cars):
        cars["k"] = (cars.x // 2).astype(int).astype(str) + "_" + (cars.y // 2).astype(int).astype(str)
        cars = cars.drop_duplicates("k").drop(columns="k")
    cars.to_file(out, layer="cars", driver="GPKG")
    print("veg blobs", len(vg), vg.context.value_counts().to_dict() if len(vg) else {}, "| markings", len(mk), "| crossings", len(cr), "| cars", len(cars),
          cars.context.value_counts().to_dict() if len(cars) else {})


if __name__ == "__main__":
    main()
