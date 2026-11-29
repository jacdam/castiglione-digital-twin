"""21 — Remove trees that stand where no tree can be: swimming pools, sports fields, carriageways.

Reads outputs/map/trees.bin (Float32 [x, y, z, height, crown_radius, type], scene coords; written by 09 + 16) and drops
every tree whose trunk lies inside
  * DBGT ATTR_SP pools (01) and sports fields (02), buffered by the crown radius (canopy must not hang over them),
  * DBGT vehicular carriageways (AC_VEI sub-areas, ground level), shrunk by 0.5 m so roadside trees on the kerb stay.
DBGT isolated trees / tree rows (real survey points) are removed too when they fall in those areas (data conflicts).
The unfiltered file is kept as trees_unfiltered.bin; re-running starts from it, so the step is idempotent.
"""
import sys, json, shutil
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, geopandas as gpd, shapely

MAP = OUTPUTS / "map"
O = json.loads((OUTPUTS / "origin.json").read_text())
OX, OY = O["origin_x"], O["origin_y"]


def main():
    src = MAP / "trees_unfiltered.bin"
    if not src.exists(): shutil.copy(MAP / "trees.bin", src)
    T = np.fromfile(src, "<f4").reshape(-1, 6)
    E, N = T[:, 0] + OX, -T[:, 2] + OY
    pts = shapely.points(E, N)
    at = gpd.read_file(DBGT_DIR / "ATTR_SP.shp")
    ty = at.ATTR_SP_TY.astype(str).str[:2]
    pools = [shapely.force_2d(g) for g in at[ty == "01"].geometry]
    fields = [shapely.force_2d(g) for g in at[ty == "02"].geometry]
    av = gpd.read_file(DBGT_DIR / "AC_VEI_AC_VEI_SUP_SR.shp")
    av = av[av.AC_VEI_SED.astype(str) == "01"]
    zon = av.AC_VEI_ZON.astype(str)
    roads = [shapely.force_2d(g).buffer(-0.5) for g in av[~zon.isin(["0301", "0307", "0204"])].geometry]   # not parking / yards / squares
    roads = [g for g in roads if not g.is_empty]
    drop = np.zeros(len(T), bool); why = {}
    for name, polys, grow in (("piscine", pools, True), ("campi sportivi", fields, True), ("strade", roads, False)):
        if not polys: why[name] = 0; continue
        tree = shapely.STRtree(polys)
        if grow:     # trunk within crown radius of the area -> canopy overhangs it
            m = np.zeros(len(T), bool)
            for r in np.unique(np.round(T[:, 4] * 2) / 2):
                sel = np.round(T[:, 4] * 2) / 2 == r
                hit = tree.query(pts[sel], predicate="dwithin", distance=float(r) * 0.8)
                idx = np.flatnonzero(sel)[np.unique(hit[0])]; m[idx] = True
        else:
            hit = tree.query(pts, predicate="within"); m = np.zeros(len(T), bool); m[np.unique(hit[0])] = True
        why[name] = int((m & ~drop).sum()); drop |= m
    (MAP / "trees.bin").write_bytes(T[~drop].astype("<f4").tobytes())
    print(f"trees {len(T)} -> {int((~drop).sum())}; removed: " + ", ".join(f"{k} {v}" for k, v in why.items()))


if __name__ == "__main__":
    main()
