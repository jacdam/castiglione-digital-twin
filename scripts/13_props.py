"""13 — Urban detail props from DBGT 2020 (stylised 3D dressing on real geometries).

Real geometry (DBGT)        -> what is generated (positions/derived, objects stylised)
  AC_VEI zone 0301 parking  -> painted stall lines in the texture + parked cars (~45 % occupancy) aligned to the
                               parking's long axis; tree row on parkings > 300 m² (common local pattern)
  AR_VRD 04 aiuola          -> raised flower bed with kerb (0.25 m) + low shrubs
  AR_VRD 01 giardino        -> perimeter hedge on sides not adjacent to buildings, shrubs/flowers inside
  ATTR_SP 01 vasca/piscina  -> pool basin with coping; ATTR_SP 02 campo -> field lines in the texture
  AC_PED 01 marciapiede     -> kerb strip (0.15 m) along the carriageway edge
  road centrelines in urban chunks -> street lamps every ~28 m, alternating sides
  piazza / largo / pedestrian areas -> benches
Everything gets ground Z from the map heightfield. Outputs: outputs/map/props.glb (one node per category),
outputs/map/props_instances.json (cars, lamps, benches as instances), texture overlays in tex/*_hi.jpg.
"""
import sys, json, warnings
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, pandas as pd, geopandas as gpd, pyogrio, shapely, trimesh
from shapely.geometry import LineString, Polygon, MultiPolygon, Point
from shapely import affinity
import rasterio.features as rf
from rasterio.transform import from_bounds
from PIL import Image
import terrain_sampler as TS
warnings.filterwarnings("ignore")

D = DBGT_DIR
MAP = OUTPUTS / "map"
O = json.loads((OUTPUTS / "origin.json").read_text())
OX, OY, OZ = O["origin_x"], O["origin_y"], O["origin_z"]
RNG = np.random.default_rng(11)
YUP = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], float)


def gz(E, N):
    return TS.sample(OUTPUTS, E, N)


def flat(gs):
    return [shapely.force_2d(shapely.make_valid(g)) for g in gs if g is not None]


def polys(g):
    return [p for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and p.area > 0.3]


def main_axis(poly):
    c = np.asarray(poly.minimum_rotated_rectangle.exterior.coords)
    e = [c[1] - c[0], c[2] - c[1]]
    L = [np.hypot(*x) for x in e]
    v = e[int(np.argmax(L))]
    return np.degrees(np.arctan2(v[1], v[0])), max(L), min(L)


class Builder:
    def __init__(self):
        self.parts = {}

    def add(self, cat, mesh, color):
        mesh.visual.face_colors = list(color) + [255]
        self.parts.setdefault(cat, []).append(mesh)

    def slab(self, cat, poly, z0, h, color):
        """Extrude a 2D polygon (EPSG coords) from absolute z0 by h; ground-following is handled by z0 = min ground."""
        for p in polys(poly):
            try:
                q = Polygon(np.asarray(p.exterior.coords) - [OX, OY], [np.asarray(i.coords) - [OX, OY] for i in p.interiors])
                m = trimesh.creation.extrude_polygon(q, h)
                m.apply_translation((0, 0, z0 - OZ))
                self.add(cat, m, color)
            except Exception:
                pass

    def export(self, path):
        sc = trimesh.Scene()
        for cat, ms in self.parts.items():
            m = trimesh.util.concatenate(ms); m.apply_transform(YUP)
            sc.add_geometry(m, node_name=cat, geom_name=cat)
        sc.export(path, include_normals=True)
        return {k: len(v) for k, v in self.parts.items()}


def ground_min(poly):
    c = np.asarray(poly.exterior.coords)
    return float(np.nanmin(gz(c[:, 0], c[:, 1])))


def main():
    B = Builder()
    inst = {"car": [], "lamp": [], "bench": [], "shrub": [], "flower": []}
    bld = gpd.read_file(PROCESSED / "castiglione_buildings.gpkg", layer="buildings")
    bu = shapely.union_all(bld.geometry.values)
    btree = shapely.STRtree(list(bld.geometry.values))
    overlays = []  # (geometry, rgb, width_m) painted onto hi textures

    # ---------------------------------------------------------- parking
    v = gpd.read_file(D / "AC_VEI_AC_VEI_SUP_SR.shp")
    park = flat(v[v.AC_VEI_ZON.astype(str) == "0301"].geometry)
    CAR_COL = [(200, 200, 205), (40, 42, 48), (150, 25, 30), (225, 225, 225), (70, 90, 130), (120, 120, 125), (30, 60, 45), (180, 160, 120)]
    n_cars = 0
    det = PROCESSED / "ortho_detections.gpkg"
    det_cars = gpd.read_file(det, layer="cars") if det.exists() else gpd.GeoDataFrame(geometry=[], crs=CRS)
    st_axes = gpd.read_file(PROCESSED / "castiglione_streets.gpkg", layer="streets")
    S_ax = shapely.STRtree(list(st_axes.geometry))
    for r in det_cars.itertuples():
        th = np.radians(r.angle_deg); u = np.array([np.cos(th), np.sin(th)])
        # snap orientation to the street axis (parallel or perpendicular) when within 25°
        s_ = st_axes.geometry.iloc[S_ax.nearest(r.geometry)]; pp = s_.project(r.geometry)
        a0, a1 = s_.interpolate(max(pp - 3, 0)), s_.interpolate(pp + 3)
        w = np.array([a1.x - a0.x, a1.y - a0.y]); w /= np.linalg.norm(w) + 1e-9
        for cand in (w, np.array([-w[1], w[0]])):
            if abs(u @ cand) > np.cos(np.radians(25)):
                u = cand * np.sign(u @ cand); break
        col = np.array([r.r, r.g, r.b], float)
        col = col if (col.max() - col.min()) > 30 else CAR_COL[RNG.integers(len(CAR_COL))]  # keep strong colours, else palette
        z = float(gz([r.x], [r.y])[0])
        inst["car"].append([r.x - OX, z - OZ, -(r.y - OY), float(np.degrees(np.arctan2(u[1], u[0]))), *[int(v_) for v_ in col]])
        n_cars += 1
    det_pts = shapely.STRtree(list(det_cars.geometry)) if len(det_cars) else None
    for pg in park:
        for p in polys(pg):
            ang, L, W = main_axis(p)
            a = np.radians(ang); u = np.array([np.cos(a), np.sin(a)]); n = np.array([-u[1], u[0]])
            c = np.array(p.centroid.coords[0])
            # rows of 2.5 x 5 m stalls perpendicular to the long axis; one row if narrow, two with aisle if wide
            rows = [0.0] if W < 11 else [-(W / 2 - 2.7), (W / 2 - 2.7)]
            for off in rows:
                for s in np.arange(-L / 2 + 1.5, L / 2 - 1.2, 2.5):
                    ctr = c + u * s + n * off
                    stall = Polygon([ctr + u * dx + n * dy for dx, dy in ((-1.25, -2.5), (1.25, -2.5), (1.25, 2.5), (-1.25, 2.5))])
                    if not p.buffer(0.2).contains(stall):
                        continue
                    overlays.append((LineString([ctr + u * 1.25 - n * 2.4, ctr + u * 1.25 + n * 2.4]), (236, 236, 230), 0.12))
                    near_det = det_pts is not None and det_pts.query(stall.buffer(2.5), predicate="intersects").size > 0
                    if not near_det and RNG.random() < 0.3 and not btree.query(stall, predicate="intersects").size:
                        z = float(gz([ctr[0]], [ctr[1]])[0])
                        inst["car"].append([ctr[0] - OX, z - OZ, -(ctr[1] - OY), float(np.degrees(np.arctan2(n[1], n[0]))) + (180 if RNG.random() < .5 else 0),
                                            *CAR_COL[RNG.integers(len(CAR_COL))]])
                        n_cars += 1
            if p.area > 300:
                edge = LineString([c - u * (L / 2 - 2), c + u * (L / 2 - 2)])
                for d in np.arange(3, edge.length, 9):
                    q = np.array(edge.interpolate(d).coords[0])
                    inst["shrub"].append([q[0] - OX, float(gz([q[0]], [q[1]])[0]) - OZ, -(q[1] - OY), 7.0, 2.4, 0])  # tree in parking
    # ---------------------------------------------------------- flower beds (aiuole) and gardens
    vr = gpd.read_file(D / "AR_VRD_AR_VRD_SUP.shp").merge(pyogrio.read_dataframe(D / "AR_VRD.dbf", read_geometry=False)[["CLASSID", "AR_VRD_TY"]],
                                                             left_on="CLASSREF", right_on="CLASSID", how="left")
    vr["g"] = flat(vr.geometry)
    for g in vr[vr.AR_VRD_TY.astype(str).str.startswith("04")].g:
        for p in polys(g):
            z0 = ground_min(p) - 0.3
            ring = p.boundary.buffer(0.12, cap_style=2, join_style=2).intersection(p.buffer(0.01))
            B.slab("cordoli", ring, z0, 0.3 + 0.25, (200, 196, 186))
            B.slab("aiuole", p.buffer(-0.12), z0, 0.3 + 0.18, (96, 70, 48))
            for q in sample_pts(p.buffer(-0.5), 1.2):
                inst["flower"].append([q[0] - OX, float(gz([q[0]], [q[1]])[0]) + 0.18 - OZ, -(q[1] - OY), RNG.uniform(0.4, 0.8), RNG.uniform(0.3, 0.5), int(RNG.integers(4))])
    for g in vr[vr.AR_VRD_TY.astype(str).str.startswith("01")].g:
        for p in polys(g):
            # hedge along garden edges that are not against a building (≥ 1.5 m away from walls)
            edge = p.boundary.difference(bu.buffer(1.5))
            for e in getattr(edge, "geoms", [edge]):
                if e.length > 2:
                    hed = e.buffer(0.35, cap_style=2).intersection(p.buffer(0.05))
                    if not hed.is_empty:
                        B.slab("siepi_giardino", hed, ground_min(p) - 0.3, 0.3 + RNG.uniform(0.9, 1.4), (58, 98, 50))
            inner = p.buffer(-1.5).difference(bu.buffer(1.0))
            for q in sample_pts(inner, 6.0 if p.area < 2000 else 9.0):
                inst["shrub"].append([q[0] - OX, float(gz([q[0]], [q[1]])[0]) - OZ, -(q[1] - OY), RNG.uniform(0.8, 1.8), RNG.uniform(0.6, 1.1), 1])
            for q in sample_pts(inner, 4.0)[:12]:
                inst["flower"].append([q[0] - OX, float(gz([q[0]], [q[1]])[0]) - OZ, -(q[1] - OY), RNG.uniform(0.3, 0.6), RNG.uniform(0.3, 0.5), int(RNG.integers(4))])
    # ---------------------------------------------------------- pools & sport fields
    at = gpd.read_file(D / "ATTR_SP.shp"); at["g"] = flat(at.geometry)
    for t, g in zip(at.ATTR_SP_TY.astype(str), at.g):
        for p in polys(g):
            z0 = ground_min(p)
            if t.startswith("01"):
                B.slab("bordo_piscina", p.buffer(0.6, join_style=2).difference(p), z0 - 0.3, 0.42, (225, 220, 208))
                B.slab("acqua_piscina", p, z0 - 0.3, 0.22, (70, 175, 215))
            elif t.startswith("02"):
                ang, L, W = main_axis(p)
                r = p.minimum_rotated_rectangle.buffer(-1.0, join_style=2)
                overlays.append((r.exterior, (245, 245, 240), 0.15))
                c = r.centroid; a = np.radians(ang + 90)
                overlays.append((LineString([(c.x - np.cos(a) * W, c.y - np.sin(a) * W), (c.x + np.cos(a) * W, c.y + np.sin(a) * W)]).intersection(r), (245, 245, 240), 0.15))
                overlays.append((c.buffer(min(W, L) * 0.12).exterior, (245, 245, 240), 0.15))
    # ---------------------------------------------------------- kerbs along sidewalks
    ped = gpd.read_file(D / "AC_PED_AC_PED_SUP_SR.shp")
    for g in flat(ped[ped.AC_PED_ZON.astype(str) == "01"].geometry):
        for p in polys(g):
            B.slab("marciapiedi", p, ground_min(p) - 0.3, 0.3 + 0.14, (196, 190, 180))
    # ---------------------------------------------------------- street lamps (urban chunks only) and benches
    st = gpd.read_file(PROCESSED / "castiglione_streets.gpkg", layer="streets")
    urban = bld.geometry.buffer(40).union_all()
    for line, kind in zip(st.geometry, st.kind):
        if kind != "strada":
            continue
        seg = line.intersection(urban)
        for s in getattr(seg, "geoms", [seg]):
            if s.is_empty or s.length < 20 or s.geom_type != "LineString":
                continue
            for k, d in enumerate(np.arange(10, s.length, 28)):
                p0 = np.array(s.interpolate(d).coords[0]); p1 = np.array(s.interpolate(min(d + 1, s.length)).coords[0])
                t = p1 - p0; t /= max(np.hypot(*t), 1e-6); nrm = np.array([-t[1], t[0]]) * (1 if k % 2 else -1)
                q = p0 + nrm * 3.6
                if btree.query(Point(q).buffer(0.4), predicate="intersects").size:
                    q = p0 - nrm * 3.6
                    if btree.query(Point(q).buffer(0.4), predicate="intersects").size:
                        continue
                inst["lamp"].append([q[0] - OX, float(gz([q[0]], [q[1]])[0]) - OZ, -(q[1] - OY), float(np.degrees(np.arctan2(-nrm[1], -nrm[0])))])
    sq = [g for z, g in zip(v.AC_VEI_ZON.astype(str), flat(v.geometry)) if z == "0204"]
    sq += [g for z, g in zip(ped.AC_PED_ZON.astype(str), flat(ped.geometry)) if z == "09"]
    aa = gpd.read_file(D / "AATT.shp")
    for g in sq:
        for p in polys(g):
            b = p.boundary
            for d in np.arange(4, b.length, 9):
                q = np.array(b.interpolate(d).coords[0]); q2 = np.array(b.interpolate(d + 0.5).coords[0])
                t = q2 - q; t /= max(np.hypot(*t), 1e-6); nrm = np.array([-t[1], t[0]])
                if not p.contains(Point(q + nrm * 1.2)): nrm = -nrm
                q = q + nrm * 1.2
                if p.contains(Point(q)) and not btree.query(Point(q).buffer(1), predicate="intersects").size:
                    inst["bench"].append([q[0] - OX, float(gz([q[0]], [q[1]])[0]) - OZ, -(q[1] - OY), float(np.degrees(np.arctan2(t[1], t[0])))])
    counts = B.export(MAP / "props.glb")
    (MAP / "props_instances.json").write_text(json.dumps({k: np.round(np.array(v, float), 2).tolist() for k, v in inst.items()}))
    paint_overlays(overlays)
    gpd.GeoDataFrame({"rgb": [",".join(map(str, o[1])) for o in overlays], "width_m": [o[2] for o in overlays]},
                     geometry=[o[0] for o in overlays], crs=CRS).to_file(PROCESSED / "paint_overlays.gpkg", layer="paint", driver="GPKG")
    print("meshes:", counts, " instances:", {k: len(v) for k, v in inst.items()})


def sample_pts(poly, spacing):
    if poly is None or poly.is_empty:
        return []
    x0, y0, x1, y1 = poly.bounds
    xs = np.arange(x0 + spacing / 2, x1, spacing); ys = np.arange(y0 + spacing / 2, y1, spacing)
    if not len(xs) or not len(ys):
        return []
    X, Y = np.meshgrid(xs, ys)
    P = np.c_[X.ravel(), Y.ravel()] + RNG.uniform(-spacing * .35, spacing * .35, (X.size, 2))
    return P[shapely.contains_xy(poly, P[:, 0], P[:, 1])].tolist()


def paint_overlays(overlays):
    """Burn parking stall lines and sport-field markings into hi-res chunk textures (idempotent: starts from the
    clean photo/carto texture saved as *_base_hi.jpg)."""
    if not overlays:
        return
    M = json.loads((MAP / "manifest.json").read_text())
    geoms = [o[0].buffer(o[2] / 2, cap_style=2) for o in overlays]
    cols = [o[1] for o in overlays]
    gi = shapely.STRtree(geoms)
    import shutil
    for c in M["chunks"]:
        b = (c["e0"], c["n0"], c["e0"] + 500, c["n0"] + 500)
        idx = gi.query(shapely.box(*b))
        if not len(idx):
            continue
        hi = MAP / "tex" / f"{c['id']}_hi.jpg"; base = MAP / "tex" / f"{c['id']}_base_hi.jpg"
        if not base.exists(): shutil.copy(hi, base)
        im = np.asarray(Image.open(base).convert("RGB")).copy()
        n = im.shape[0]
        T = from_bounds(*b, n, n)
        lab = rf.rasterize(((geoms[k], int(k) + 1) for k in idx), out_shape=(n, n), transform=T, fill=0, dtype="int32", all_touched=True)
        m = lab > 0
        carr = np.array(cols, np.float32)
        im[m] = (im[m] * 0.25 + carr[lab[m] - 1] * 0.75).astype(np.uint8)
        Image.fromarray(im).save(hi, quality=88)


if __name__ == "__main__":
    main()
