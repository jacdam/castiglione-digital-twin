"""06 — Building height reconstruction and final data model.

Height hierarchy (per footprint):
  L1 'measured_dbgt'      DBGT UN_VOL photogrammetric extrusion: eaves_z = UN_VOL_QE; ground_z = base ring Z (at
                          ground, UN_VOL_POR=01) or parent EDIFC base ring; height_eaves = eaves_z - ground_z.
                          Ridge/roof top from LiDAR DSM when available (else roof-shape rule).
  L2 'lidar_dsm_dtm'      nDSM = DSM_last - DTM (1 m LiDAR), robust percentiles inside footprint (-0.75 m buffer).
                          Used for footprints without DBGT heights (EDI_MIN, OSM). DSM_first vs DSM_last gap
                          flags vegetation (multi-return) contamination.
  L3 'attribute_osm'      OSM height / building:levels.
  L4 'estimated_typology' type-based default (sheds 2.5 m, generic 6.0 m ~ 2 floors).
"""
import sys, sqlite3
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, pandas as pd, geopandas as gpd, rasterio
from rasterio.sample import sample_gen

FLOOR_H = 3.0  # m, typical inter-storey height for central-Italian masonry housing


def num(s):
    return pd.to_numeric(pd.Series(s).astype(str).str.replace(",", ".").str.extract(r"([0-9.]+)")[0], errors="coerce")


def main():
    fp = gpd.read_file(INTER / "footprints_unified.gpkg", layer="footprints")
    osm = gpd.read_file(INTER / "base.gpkg", layer="osm_buildings")
    roofs = gpd.read_file(INTER / "base.gpkg", layer="dbgt_elemento_copertura")

    # ---- LiDAR stats per footprint
    con = sqlite3.connect(INTER / "lidar_samples.sqlite")
    s = pd.read_sql("SELECT * FROM s", con)
    s["nd_last"] = s.dsm_last - s.dtm
    s["nd_first"] = s.dsm_first - s.dtm
    s["veg"] = (s.dsm_first - s.dsm_last) > 1.0
    g = s.groupby("fid")
    L = pd.DataFrame({
        "lidar_n": g.size(),
        "lidar_valid": g.dtm.count(),
        "dtm_min": g.dtm.min(), "dtm_med": g.dtm.median(),
        "dsm_p10": g.dsm_last.quantile(0.1), "dsm_p50": g.dsm_last.median(), "dsm_p90": g.dsm_last.quantile(0.9),
        "dsm_max": g.dsm_last.max(),
        "ndsm_p50": g.nd_last.median(), "ndsm_p90": g.nd_last.quantile(0.9), "ndsm_p10": g.nd_last.quantile(0.1),
        "veg_frac": g.veg.mean(),
    })
    fp = fp.merge(L, left_on="footprint_id", right_index=True, how="left")

    # ---- Copernicus GLO-30 (fallback ground only where LiDAR missing). Its EGM2008 heights ≈ IGM orthometric ±~1 m.
    cop = RAW / "elevation" / "copernicus_glo30_N42_E012.tif"
    if cop.exists():
        with rasterio.open(cop) as r:
            pts = fp.geometry.representative_point().to_crs(r.crs)
            fp["copdem_z"] = [v[0] for v in r.sample([(p.x, p.y) for p in pts])]

    # ---- OSM tags joined by largest overlap
    osm = osm[["osm_ref", "height", "building_levels", "roof_shape", "roof_height", "roof_levels", "geometry"]]
    sj = gpd.overlay(fp[["footprint_id", "geometry"]], osm, how="intersection", keep_geom_type=True)
    sj["a"] = sj.area
    sj = sj.sort_values("a").drop_duplicates("footprint_id", keep="last").set_index("footprint_id")
    for c in ("osm_ref", "height", "building_levels", "roof_shape", "roof_height", "roof_levels"):
        fp["osm_" + c.replace("osm_", "")] = fp.footprint_id.map(sj[c])

    # ---- DBGT roof elements (ELE_CP: only type 07 pensilina/tettoia in this municipality)
    # A footprint is a canopy only if most of it is covered by a DBGT roof element (touching is not enough)
    from shapely import force_2d
    ru = force_2d(roofs.union_all())
    fp["dbgt_roof_element"] = (fp.geometry.intersection(ru).area / fp.area) > 0.5

    # ================= ground elevation
    # NOTE: in the Regione Lazio shapefile export the UN_VOL ring Z equals UN_VOL_QE (the extrusion/eaves level),
    # not the base. Per-unit base = UN_VOL_QE - UN_VOL_AV (unit's own ground on sloping sites — the parent
    # building's minimum ground can be far lower for buildings stepping down the tuff cliff). Agreement with the
    # parent 3D base ring: median 0.00 m. Fallback: parent building's 3D base ring (min ground contact).
    ground = pd.Series(np.nan, index=fp.index); gm = pd.Series(None, index=fp.index, dtype=object)
    m = fp.dbgt_extrusion_z.notna() & fp.dbgt_height_av.notna()
    ground[m] = (fp.dbgt_extrusion_z - fp.dbgt_height_av)[m]; gm[m] = "DBGT UN_VOL_QE - UN_VOL_AV"
    m = ground.isna() & fp.parent_ground_z.notna() & fp.source.str.startswith("DBGT")
    ground[m] = fp.parent_ground_z[m]; gm[m] = "DBGT parent building 3D base ring (min ground contact)"
    m = ground.isna() & fp.dtm_min.notna()
    ground[m] = fp.dtm_min[m]; gm[m] = "LiDAR DTM 1m (min inside footprint)"
    m = ground.isna() & fp.get("copdem_z", pd.Series(np.nan, index=fp.index)).notna()
    ground[m] = fp.copdem_z[m] - 0; gm[m] = "Copernicus GLO-30 (DSM! approximate)"
    fp["ground_elevation_m"] = ground.round(2); fp["ground_method"] = gm

    # ================= eaves / roof
    eaves = pd.Series(np.nan, index=fp.index); hm = pd.Series(None, index=fp.index, dtype=object)
    conf = pd.Series(np.nan, index=fp.index)
    m1 = fp.dbgt_extrusion_z.notna()
    eaves[m1] = fp.dbgt_extrusion_z[m1]; hm[m1] = "L1_measured_dbgt_photogrammetry"; conf[m1] = 0.9

    lid_ok = (fp.lidar_valid >= 1) & fp.ndsm_p90.notna()
    lid_bld = lid_ok & (fp.ndsm_p50 > 1.8) & (fp.veg_frac < 0.5)
    m2 = eaves.isna() & lid_bld
    # eaves ≈ lower-middle of the roof surface (p50 of DSM_last); ridge ≈ p90
    eaves[m2] = fp.dsm_p50[m2]; hm[m2] = "L2_derived_lidar_ndsm"
    conf[m2] = np.clip(0.8 - 0.4 * fp.veg_frac[m2] - 0.3 * (fp.lidar_valid[m2] < 4), 0.3, 0.8)

    oh = num(fp.osm_height).values; ol = num(fp.osm_building_levels).values
    m3 = eaves.isna() & ~np.isnan(oh) & ground.notna()
    eaves[m3] = ground[m3] + oh[m3]; hm[m3] = "L3_attribute_osm_height"; conf[m3] = 0.5
    m3b = eaves.isna() & ~np.isnan(ol) & ground.notna()
    eaves[m3b] = ground[m3b] + ol[m3b] * FLOOR_H; hm[m3b] = "L3_attribute_osm_levels"; conf[m3b] = 0.4

    small = fp.source.eq("DBGT2020_EDI_MIN") | fp.tipologia.fillna("").str.contains("tettoia|baracca|box|serra|silos|shed|garage|hut|roof", case=False)
    default = np.where(small, 2.5, 6.0)
    m4 = eaves.isna() & ground.notna()
    eaves[m4] = ground[m4] + default[m4]; hm[m4] = "L4_estimated_typology"; conf[m4] = 0.15

    fp["eaves_elevation_m"] = eaves.round(2)
    fp["height_m"] = (eaves - ground).round(2)
    # Units not at ground (sottopassaggio/aggetto): vertical extent is UN_VOL_AV; underground units have no visible height.
    raised = fp.dbgt_portion.isin(["soffitto di sottopassaggio", "ad aggetto", "soffitto di portico"]) & fp.dbgt_height_av.notna()
    fp.loc[raised, "height_m"] = fp.dbgt_height_av[raised]
    # Mesh base: never float — extend walls down to the lowest available ground estimate (hidden by terrain).
    low = pd.concat([fp.ground_elevation_m, fp.parent_ground_z, fp.dtm_min], axis=1).min(axis=1)
    fp["unit_base_elevation_m"] = np.where(raised, fp.eaves_elevation_m - fp.height_m, low).round(2)
    fp["dbgt_height_av_m"] = fp.dbgt_height_av
    fp["height_method"] = hm; fp["height_confidence"] = conf.round(2)

    # ================= roof shape & roof top
    os_ = fp.osm_roof_shape.fillna("")
    # Roof relief from the LiDAR surface itself (independent of the DBGT/LiDAR epoch offset):
    # spread = p90 - p10 of DSM_last over >= 6 interior samples, after vegetation screening.
    spread = fp.dsm_p90 - fp.dsm_p10
    lid_roof = lid_ok & (fp.lidar_valid >= 6) & (fp.veg_frac.fillna(1) < 0.3)
    roof_shape = np.select(
        [os_ != "", fp.dbgt_roof_element, fp.tipologia.fillna("").str.contains("tettoia|baracca", case=False),
         lid_roof & (spread >= 0.5) & (fp.footprint_area_m2 > 25), lid_roof & (spread < 0.5)],
        [os_, "flat_canopy", "flat", "pitched_lidar", "flat_lidar"], default="gabled_assumed")
    fp["roof_shape"] = roof_shape
    rh = pd.Series(np.nan, index=fp.index); rm = pd.Series(None, index=fp.index, dtype=object)
    mr = fp.roof_shape.eq("pitched_lidar")
    # ridge rise above eaves ≈ (max - p10) of roof surface samples (interior points never reach the eave line exactly)
    rh[mr] = (fp.dsm_max[mr] - fp.dsm_p10[mr]).clip(0.5, 6); rm[mr] = "LiDAR DSM (max - p10) inside footprint"
    orh = num(fp.osm_roof_height).values
    mo = rh.isna() & ~np.isnan(orh); rh[mo] = orh[mo]; rm[mo] = "OSM roof:height"
    flat = fp.roof_shape.isin(["flat", "flat_lidar", "flat_canopy"])
    rh[rh.isna() & flat] = 0.0; rm[rm.isna() & flat] = "flat (0)"
    # Typical Tuscia-area clay-tile roof: ~30% pitch -> rise ≈ 0.15 * short side
    from shapely import minimum_rotated_rectangle
    sh = np.array([min(np.hypot(*d) for d in np.diff(np.array(minimum_rotated_rectangle(g).exterior.coords)[:3], axis=0)) for g in fp.geometry])
    mest = rh.isna(); rh[mest] = np.clip(0.15 * sh[mest], 0.3, 4.0); rm[mest] = "estimated (30% pitch on short side)"
    fp["roof_height_m"] = rh.round(2); fp["roof_height_method"] = rm
    fp["roof_elevation_m"] = (fp.eaves_elevation_m + fp.roof_height_m).round(2)
    fp["total_height_m"] = (fp.roof_elevation_m - fp.ground_elevation_m).round(2)

    # ================= levels
    lv = pd.Series(np.nan, index=fp.index); lm = pd.Series(None, index=fp.index, dtype=object)
    mo = ~np.isnan(ol); lv[mo] = ol[mo]; lm[mo] = "OSM building:levels"
    me = lv.isna() & fp.height_m.notna()
    lv[me] = np.maximum(1, np.round(fp.height_m[me] / FLOOR_H)); lm[me] = "derived: height_m / 3.0 m"
    fp["levels"] = lv.astype("Int64"); fp["levels_method"] = lm

    # ================= volume (eaves prism + roof wedge ≈ half the roof height for pitched roofs)
    h = fp.height_m.clip(lower=0)
    fp["volume_m3"] = (fp.footprint_area_m2 * (h + np.where(flat, 0, 0.5 * fp.roof_height_m))).round(1)

    # ================= QC flags
    fp["lidar_dbgt_eaves_diff_m"] = (fp.dsm_p50 - fp.dbgt_extrusion_z).round(2)
    flags = []
    for r in fp.itertuples():
        f = []
        if not r.geom_valid_in: f.append("geometry_repaired")
        if r.height_m is not None and r.height_m < 1.5 and not r.underground: f.append("implausibly_low")
        if r.height_m is not None and r.height_m > 30: f.append("implausibly_high")
        if pd.notna(r.lidar_dbgt_eaves_diff_m) and abs(r.lidar_dbgt_eaves_diff_m) > 3: f.append("lidar_dbgt_disagree>3m")
        if pd.notna(r.veg_frac) and r.veg_frac > 0.3: f.append("vegetation_in_footprint")
        if pd.notna(r.ndsm_p50) and r.ndsm_p50 < 1.0 and pd.notna(r.lidar_dbgt_eaves_diff_m) and r.lidar_dbgt_eaves_diff_m < -3:
            f.append("lidar_bare_ground:built_after_lidar_or_demolished")
        if pd.isna(r.lidar_n): f.append("no_lidar")
        flags.append(";".join(f))
    fp["qc_flags"] = flags
    fp["building_id"] = ["CTV_%05d" % (i + 1) for i in range(len(fp))]
    fp["height_class"] = fp.height_method.str.extract(r"^(L\d)")[0].map(
        {"L1": "measured", "L2": "derived", "L3": "attribute", "L4": "estimated"})

    cols = ["building_id", "footprint_id", "source_id", "source", "parent_building_id", "tipologia", "stato", "uso", "nome",
            "footprint_area_m2", "perimeter_m", "ground_elevation_m", "ground_method", "unit_base_elevation_m", "eaves_elevation_m",
            "roof_elevation_m", "height_m", "total_height_m", "dbgt_height_av_m", "levels", "levels_method", "roof_shape",
            "roof_height_m", "roof_height_method", "volume_m3", "height_method", "height_class", "height_confidence",
            "dbgt_portion", "parent_class", "geom_valid_in", "underground", "source_date", "lidar_n", "lidar_valid", "dtm_min", "dsm_p10", "dsm_p50", "dsm_max", "dsm_p90",
            "ndsm_p50", "ndsm_p90", "veg_frac", "lidar_dbgt_eaves_diff_m", "osm_osm_ref" if "osm_osm_ref" in fp else "osm_ref",
            "osm_height", "osm_building_levels", "osm_roof_shape", "qc_flags", "geometry"]
    cols = [c for c in cols if c in fp.columns]
    out = gpd.GeoDataFrame(fp[cols], geometry="geometry", crs=CRS).rename(columns={"osm_osm_ref": "osm_ref"})
    out.to_file(PROCESSED / "castiglione_buildings.gpkg", layer="buildings", driver="GPKG")
    out.to_crs(4326).to_file(PROCESSED / "castiglione_buildings.geojson", driver="GeoJSON")
    out.drop(columns="geometry").to_csv(PROCESSED / "castiglione_buildings.csv", index=False)
    print(out.height_method.value_counts().to_string())
    print(out[["height_m", "total_height_m", "volume_m3"]].describe().round(2).to_string())


if __name__ == "__main__":
    main()
