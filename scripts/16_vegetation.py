"""16 — 3D vegetation from orthophoto canopy (areas the DBGT does not map as green).

Each detected canopy polygon (14_detect.py, layer veg_blobs) becomes:
  * < 6 m²    -> shrub / hedge piece (height 0.8–1.6 m)
  * >= 6 m²   -> trees packed inside the polygon with crown radius ~ sqrt(area/π) for small blobs, 2.5–4 m crowns on
                 a jittered grid for large canopies; height ≈ 2.2 × crown radius (typical Mediterranean broadleaf).
Elongated narrow blobs (width < 2 m) along garden edges become hedges (3D ribbons in props).
Appends to outputs/map/trees.bin (types 0 broadleaf, 3 shrub) and writes hedges to outputs/map/veg_hedges.glb.
The original DBGT-derived trees are kept in trees_dbgt.bin for rollback.
"""
import sys, json, shutil, warnings
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, geopandas as gpd, shapely, trimesh
import terrain_sampler as TS
warnings.filterwarnings("ignore")

MAP = OUTPUTS / "map"
O = json.loads((OUTPUTS / "origin.json").read_text())
OX, OY, OZ = O["origin_x"], O["origin_y"], O["origin_z"]
RNG = np.random.default_rng(21)
YUP = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], float)


def main():
    v = gpd.read_file(PROCESSED / "ortho_detections.gpkg", layer="veg_blobs")
    bld = gpd.read_file(PROCESSED / "castiglione_buildings.gpkg", layer="buildings")
    bt = shapely.STRtree(list(bld.geometry.buffer(0.8)))
    T = []      # E, N, h, r, type
    hedges = []
    for g, area in zip(v.geometry, v.area_m2):
        if g.is_empty:
            continue
        rect = g.minimum_rotated_rectangle; c = np.asarray(rect.exterior.coords)
        w = min(np.hypot(*(c[1] - c[0])), np.hypot(*(c[2] - c[1])))
        if w < 1.8 and g.length > 8:
            hedges.append(g); continue
        if area < 6:
            p = g.representative_point(); r = max(0.6, np.sqrt(area / np.pi))
            T.append((p.x, p.y, RNG.uniform(0.8, 1.6), r, 3)); continue
        if area < 45:
            p = g.representative_point(); r = np.sqrt(area / np.pi) * 0.95
            T.append((p.x, p.y, min(14, r * RNG.uniform(1.9, 2.5)), r, 0)); continue
        # large canopy: pack 3 m crowns
        x0, y0, x1, y1 = g.bounds; s = 5.0
        X, Y = np.meshgrid(np.arange(x0 + s / 2, x1, s), np.arange(y0 + s / 2, y1, s))
        P = np.c_[X.ravel(), Y.ravel()] + RNG.uniform(-1.2, 1.2, (X.size, 2))
        P = P[shapely.contains_xy(g.buffer(-1.0), P[:, 0], P[:, 1])]
        if not len(P):
            P = np.array([g.representative_point().coords[0]])
        for x, y in P:
            r = RNG.uniform(2.4, 3.6); T.append((x, y, r * RNG.uniform(2.0, 2.6), r, 0))
    T = np.array(T)
    hit = bt.query(shapely.points(T[:, :2]), predicate="intersects")
    keep = np.ones(len(T), bool); keep[np.unique(hit[0])] = False
    T = T[keep]
    z = TS.sample(OUTPUTS, T[:, 0], T[:, 1])
    rows = np.c_[T[:, 0] - OX, z - OZ, -(T[:, 1] - OY), T[:, 2], T[:, 3], T[:, 4]].astype("<f4")
    base = MAP / "trees_dbgt.bin"
    if not base.exists():
        shutil.copy(MAP / "trees.bin", base)
    old = np.fromfile(base, dtype="<f4")
    (MAP / "trees.bin").write_bytes(np.concatenate([old, rows.ravel()]).astype("<f4").tobytes())
    # hedges as ribbons (height 1.2–1.8 m) following the blob shape
    ms = []
    for g in hedges:
        for p in getattr(g, "geoms", [g]):
            p = p.simplify(0.5)
            if p.is_empty or p.geom_type != "Polygon": continue
            c = np.asarray(p.exterior.coords)
            z0 = float(np.nanmin(TS.sample(OUTPUTS, c[:, 0], c[:, 1]))) - 0.3
            q = shapely.Polygon(c - [OX, OY])
            try:
                m = trimesh.creation.extrude_polygon(q, 0.3 + RNG.uniform(1.2, 1.8)); m.apply_translation((0, 0, z0 - OZ)); ms.append(m)
            except Exception:
                pass
    if ms:
        m = trimesh.util.concatenate(ms); m.visual.face_colors = [62, 104, 52, 255]; m.apply_transform(YUP)
        sc = trimesh.Scene(); sc.add_geometry(m, node_name="siepi_foto", geom_name="siepi_foto"); sc.export(MAP / "veg_hedges.glb", include_normals=True)
    print("photo vegetation: trees/shrubs", len(rows), {int(k): int(n) for k, n in zip(*np.unique(rows[:, 5], return_counts=True))}, "hedges", len(ms),
          "| total trees", (len(old) // 6) + len(rows))


if __name__ == "__main__":
    main()
