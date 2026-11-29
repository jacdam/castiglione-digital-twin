"""07 — Generate 3D meshes: one object per building, in a local metric frame (EPSG:25833 minus origin).

Walls: footprint extruded from ground_elevation_m to eaves_elevation_m (base polygon flat at ground; the DBGT
ground Z is the minimum ground-contact elevation, so walls never float on slopes).
Roofs: flat -> cap at eaves; otherwise an approximated hipped/gabled roof generated with a straight-skeleton-like
'lifted inset' (inner ring raised by roof_height_m). Roofs not from LiDAR/OSM are approximations (see attributes).
Walls extend down to the lowest map-terrain point along the footprint (foundation, hidden by terrain),
so run 09_map.py first for seamless results (07 -> 09 -> 07 on a fresh checkout).
Outputs: outputs/castiglione_buildings.glb, .obj, outputs/origin.json
"""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, pandas as pd, geopandas as gpd, trimesh
import terrain_sampler
from shapely.geometry import Polygon, MultiPolygon
from shapely import simplify
from scipy.spatial import Delaunay
import mapbox_earcut as earcut


def tri_polygon(poly):
    rings = [np.asarray(poly.exterior.coords)[:-1, :2]] + [np.asarray(r.coords)[:-1, :2] for r in poly.interiors]
    verts = np.vstack(rings)
    ends = np.cumsum([len(r) for r in rings]).astype(np.uint32)
    t = earcut.triangulate_float64(verts, ends).reshape(-1, 3)
    return verts, t


def prism(poly, z0, z1):
    V, F = [], []
    v2, t = tri_polygon(poly)
    n = len(v2)
    V.append(np.c_[v2, np.full(n, z0)]); V.append(np.c_[v2, np.full(n, z1)])
    F.append(t[:, ::-1]); F.append(t + n)  # bottom (down), top (up)
    off = 0
    for ring in [poly.exterior, *poly.interiors]:
        k = len(ring.coords) - 1
        idx = np.arange(off, off + k); nxt = np.roll(idx, -1)
        F.append(np.c_[idx, nxt, nxt + n]); F.append(np.c_[idx, nxt + n, idx + n])
        off += k
    m = trimesh.Trimesh(np.vstack(V), np.vstack(F), process=True)
    m.fix_normals()
    return m


def roof(poly, z_eaves, rh, overhang=0.35):
    """Gabled roof on the footprint's minimum rotated rectangle frame.

    Ridge runs along the long axis at z_eaves + rh; each roof vertex gets z from its distance to the ridge line
    (linear slope down to the eaves at half the short side), so complex footprints get a single clean double-pitch
    surface clipped to the footprint outline plus an eaves overhang. Gable-end triangles close the volume.
    """
    poly = poly.simplify(0.15)
    rect = poly.minimum_rotated_rectangle
    c = np.asarray(rect.exterior.coords)[:4]
    e1, e2 = c[1] - c[0], c[2] - c[1]
    if np.hypot(*e1) < np.hypot(*e2):
        c = np.roll(c, -1, axis=0); e1, e2 = e2, e1
    u = e1 / np.hypot(*e1); half = np.hypot(*e2) / 2
    if half < 0.8 or rh <= 0.05:
        return None
    n = np.array([-u[1], u[0]])
    ctr = c.mean(0)
    slope = rh / half
    roofpoly = poly.buffer(overhang, join_style=2)
    roofpoly = roofpoly if roofpoly.geom_type == "Polygon" else max(roofpoly.geoms, key=lambda g: g.area)
    # split along the ridge so each plane is planar after triangulation
    L = np.hypot(*e1) + 4 * overhang + 4
    a, b = ctr - u * L, ctr + u * L
    side1 = Polygon([a, b, b + n * (half + 5), a + n * (half + 5)])
    side2 = Polygon([a, b, b - n * (half + 5), a - n * (half + 5)])
    V, F = [], []
    off = 0
    zof = lambda xy: z_eaves + rh - slope * np.abs((xy - ctr) @ n)
    for side in (side1, side2):
        part = roofpoly.intersection(side)
        for pp in getattr(part, "geoms", [part]):
            if pp.geom_type != "Polygon" or pp.area < 0.05:
                continue
            v2, t = tri_polygon(pp)
            V.append(np.c_[v2, zof(v2)]); F.append(t + off); off += len(v2)
            # soffit (underside) slightly below the top so overhangs have thickness
            V.append(np.c_[v2, zof(v2) - 0.12]); F.append(t[:, ::-1] + off); off += len(v2)
    if not V:
        return None
    m = trimesh.Trimesh(np.vstack(V), np.vstack(F), process=True)
    return m


def gable_walls(poly, z_eaves, rh):
    """Vertical triangles closing the gable ends above the eaves line (follow the footprint outline)."""
    poly = poly.simplify(0.15)
    rect = poly.minimum_rotated_rectangle
    c = np.asarray(rect.exterior.coords)[:4]
    e1, e2 = c[1] - c[0], c[2] - c[1]
    if np.hypot(*e1) < np.hypot(*e2):
        c = np.roll(c, -1, axis=0); e1, e2 = e2, e1
    u = e1 / np.hypot(*e1); half = np.hypot(*e2) / 2
    if half < 0.8 or rh <= 0.05:
        return None
    n = np.array([-u[1], u[0]]); ctr = c.mean(0); slope = rh / half
    ring = np.asarray(poly.exterior.coords)
    V, F = [], []
    for i in range(len(ring) - 1):
        p, q = ring[i], ring[i + 1]
        zp = z_eaves + rh - slope * abs((p - ctr) @ n); zq = z_eaves + rh - slope * abs((q - ctr) @ n)
        if max(zp, zq) - z_eaves < 0.05:
            continue
        # wall strip from eaves up to roof surface along this edge (split at the ridge crossing)
        dp, dq = (p - ctr) @ n, (q - ctr) @ n
        pts = [p, q]
        if dp * dq < 0:
            t = dp / (dp - dq); pts = [p, p + (q - p) * t, q]
        for a, b in zip(pts[:-1], pts[1:]):
            za = z_eaves + rh - slope * abs((a - ctr) @ n); zb = z_eaves + rh - slope * abs((b - ctr) @ n)
            k = len(V)
            V += [(a[0], a[1], z_eaves), (b[0], b[1], z_eaves), (b[0], b[1], zb), (a[0], a[1], za)]
            F += [(k, k + 1, k + 2), (k, k + 2, k + 3)]
    if not V:
        return None
    m = trimesh.Trimesh(np.array(V), np.array(F), process=True)
    return m


def color(method):
    return {"L1": [205, 170, 140, 255], "L2": [180, 190, 210, 255], "L3": [190, 210, 170, 255]}.get(
        str(method)[:2], [230, 120, 110, 255])


def main():
    b = gpd.read_file(PROCESSED / "castiglione_buildings.gpkg", layer="buildings")
    b = b[~b.underground.fillna(False).astype(bool) & b.ground_elevation_m.notna() & b.eaves_elevation_m.notna()]
    ox, oy = [float(v) for v in b.total_bounds[:2]]
    oz = float(np.floor(b.ground_elevation_m.min()))
    c = b.geometry.centroid
    cell = (c.x // 200).astype(int).astype(str) + "_" + (c.y // 200).astype(int).astype(str)
    dense = b[cell == cell.value_counts().index[0]]
    fx, fy = dense.geometry.union_all().centroid.coords[0]
    focus = [fx - ox, float(dense.eaves_elevation_m.median()) - oz, -(fy - oy)]  # glTF Y-up coords
    (OUTPUTS / "origin.json").write_text(json.dumps({"crs": CRS, "origin_x": ox, "origin_y": oy, "origin_z": oz, "focus_gltf": focus,
        "axes": "glTF: +X=east, +Y=up (elevation), -Z=north (Y-up conversion applied by exporter)"}, indent=2))
    scene = trimesh.Scene(); objs = []
    colf = PROCESSED / "building_colors.csv"
    COL = pd.read_csv(colf).set_index("building_id") if colf.exists() else None

    for r in b.itertuples():
        geom = r.geometry
        polys = list(geom.geoms) if isinstance(geom, MultiPolygon) else [geom]
        parts = []
        if COL is not None and r.building_id in COL.index:
            cr = COL.loc[r.building_id]
            roof_rgb = (cr.roof_r, cr.roof_g, cr.roof_b); wall_rgb = (cr.wall_r, cr.wall_g, cr.wall_b)
        else:
            roof_rgb = (168, 96, 72); wall_rgb = (214, 196, 168)
        z0 = r.unit_base_elevation_m - oz  # = ground, or underside of raised units (sottopassaggio)
        z1 = r.eaves_elevation_m - oz
        if r.dbgt_portion in (None, "al suolo") or pd.isna(r.dbgt_portion):
            # Foundation: extend walls down to the lowest map-terrain point along the footprint (hidden below ground)
            ring = np.asarray((geom.geoms[0] if isinstance(geom, MultiPolygon) else geom).exterior.coords)[:, :2]
            tz = terrain_sampler.sample(OUTPUTS, ring[:, 0], ring[:, 1])
            if np.isfinite(tz).any():
                z0 = min(z0, float(np.nanmin(tz)) - 0.3 - oz)
        if z1 - z0 < 0.3:
            z1 = z0 + 0.3
        pitched = r.roof_shape not in ("flat", "flat_lidar", "flat_canopy") and (r.roof_height_m or 0) > 0.05
        for p in polys:
            p = Polygon(np.asarray(p.exterior.coords)[:, :2] - [ox, oy],
                        [np.asarray(i.coords)[:, :2] - [ox, oy] for i in p.interiors])
            if not p.is_valid or p.area < 0.5: p = p.buffer(0)
            if p.is_empty: continue
            for q in (p.geoms if isinstance(p, MultiPolygon) else [p]):
                try:
                    w = prism(q, z0, z1)
                    # walls in wall colour, top cap (visible only on flat roofs) in roof colour
                    top = np.isclose(w.vertices[:, 2], z1)
                    fc_top = top[w.faces].all(1)
                    w.visual.face_colors = np.where(fc_top[:, None], np.r_[np.asarray(roof_rgb), 255], np.r_[np.asarray(wall_rgb), 255]).astype(np.uint8)
                    parts.append(w)
                    rf = roof(q, z1, r.roof_height_m) if pitched else None
                    if rf is not None:
                        rf.visual.face_colors = np.r_[np.asarray(roof_rgb), 255].astype(np.uint8)
                        parts.append(rf)
                        gw = gable_walls(q, z1, r.roof_height_m)
                        if gw is not None:
                            gw.visual.face_colors = np.r_[np.asarray(wall_rgb), 255].astype(np.uint8); parts.append(gw)
                    elif q.area > 20:
                        # flat roof: low parapet 0.6 m
                        ring = q.difference(q.buffer(-0.25, join_style=2))
                        for rp in getattr(ring, "geoms", [ring]):
                            if rp.geom_type == "Polygon" and rp.area > 0.05:
                                pa = prism(rp, z1, z1 + 0.6)
                                pa.visual.face_colors = np.r_[np.asarray(wall_rgb) * 0.93, 255].astype(np.uint8); parts.append(pa)
                except Exception as ex:
                    print("mesh fail", r.building_id, ex)
        if not parts: continue
        m = trimesh.util.concatenate(parts)
        m.metadata.update({"building_id": r.building_id, "source": r.source, "height_m": r.height_m,
                           "height_method": r.height_method, "roof_shape": r.roof_shape})
        # glTF is Y-up: (x, y, z) -> (x, z, -y)
        m.apply_transform(np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], float))
        scene.add_geometry(m, node_name=r.building_id, geom_name=r.building_id,
                           metadata={"building_id": r.building_id})
        objs.append(r.building_id)
    scene.export(OUTPUTS / "castiglione_buildings.glb", include_normals=True)
    scene.export(OUTPUTS / "castiglione_buildings.obj")
    print("buildings meshed", len(objs))

    # Terrain is produced by 09_map.py (chunked heightfield + land-cover textures), not here.


if __name__ == "__main__":
    main()
