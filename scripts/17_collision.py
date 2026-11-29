"""17 — Collision data for the first-person walk mode (outputs/map/collision.json).

Scene coordinates (x = E - origin_x, z = -(N - origin_y)), metres:
  polys: building footprints at ground level (raised units such as underpass ceilings are excluded so you can walk
         under them; underground units excluded), simplified to 0.15 m
  walls: wall centre-lines with half thickness — DBGT MU_DIV (walls, historic town walls) and MU_SOS (retaining walls)
Fences, hedges and trees are not solid (keeps walking pleasant).
"""
import sys, json, warnings
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, geopandas as gpd, pyogrio, shapely
warnings.filterwarnings("ignore")

O = json.loads((OUTPUTS / "origin.json").read_text())
OX, OY = O["origin_x"], O["origin_y"]


def sc(c):
    c = np.asarray(c)[:, :2]
    return np.round(np.c_[c[:, 0] - OX, -(c[:, 1] - OY)], 2).ravel().tolist()


def main():
    b = gpd.read_file(PROCESSED / "castiglione_buildings.gpkg", layer="buildings")
    b = b[~b.underground.astype(bool) & b.dbgt_portion.fillna("al suolo").eq("al suolo")]
    polys = []
    for g in b.geometry:
        for p in getattr(g, "geoms", [g]):
            p = p.simplify(0.15)
            if p.area >= 1.0:
                polys.append(sc(p.exterior.coords))
    walls = []
    md = gpd.read_file(DBGT_DIR / "MU_DIV_MU_DIV_SUP_L.shp").merge(
        pyogrio.read_dataframe(DBGT_DIR / "MU_DIV.dbf", read_geometry=False)[["CLASSID", "MU_DIV_TY"]], left_on="CLASSREF", right_on="CLASSID", how="left")
    for g, t in zip(md.geometry, md.MU_DIV_TY.astype(str)):
        th = {"06": 0.45, "01": 0.6}.get(t, 0.22)
        for p in getattr(g, "geoms", [g]):
            if p is not None and p.length > 0.3:
                walls.append({"h": th, "c": sc(p.coords)})
    ms = gpd.read_file(DBGT_DIR / "MU_SOS_MSOS_SUP_L.shp")
    for g in ms.geometry:
        if g is not None and g.length > 0.3:
            walls.append({"h": 0.22, "c": sc(g.coords)})
    (OUTPUTS / "map" / "collision.json").write_text(json.dumps({"polys": polys, "walls": walls}, separators=(",", ":")))
    print("collision: buildings", len(polys), "walls", len(walls), "size KB", round((OUTPUTS / "map" / "collision.json").stat().st_size / 1024))


if __name__ == "__main__":
    main()
