"""04 — Build the unified footprint set.

Primary geometry: DBGT 2020 volumetric units (UN_VOL) — one per building part with distinct height, joined to
their parent building (EDIFC, via CEDIUV) for typology/use/state; plus DBGT minor buildings (EDI_MIN).
Supplementary: OSM buildings not overlapping any DBGT footprint (newer constructions / DBGT omissions).
Output: data/intermediate/footprints_unified.gpkg (layers: footprints, buildings_dbgt, osm_unmatched, qc_overlaps)
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, pandas as pd, geopandas as gpd, pyogrio
from shapely import force_2d, make_valid
from shapely.geometry import MultiPolygon, Polygon

BASE = INTER / "base.gpkg"
OUT = INTER / "footprints_unified.gpkg"

EDIFC_TY = {"01": "edificio generico", "02": "capannone", "03": "edificio di culto", "04": "palazzo", "05": "villa",
            "06": "castello", "07": "torre", "08": "baracca/tettoia", "09": "stazione", "10": "chiesa", "11": "rudere/monumento",
            "95": "altro"}
EDIFC_STAT = {"01": "in costruzione", "02": "diruto", "03": "esistente"}
EDI_MIN_TY = {"01": "edificio minore generico", "03": "serra", "08": "box", "14": "silos", "18": "tettoia/baracca", "95": "altro"}
UN_VOL_POR = {"01": "al suolo", "02": "ad aggetto", "03": "soffitto di portico", "04": "soffitto di sottopassaggio",
              "05": "soffitto di loggia", "06": "intermedia", "07": "sovrapposta", "08": "sotterranea", "09": "archivolto", "95": "altro"}


def clean(g):
    g = g.copy()
    g["geom_valid_in"] = g.is_valid
    g["geometry"] = g.geometry.map(lambda x: make_valid(force_2d(x)))
    g["geometry"] = g.geometry.map(lambda x: x if x.geom_type in ("Polygon", "MultiPolygon") else
                                   MultiPolygon([p for p in getattr(x, "geoms", []) if p.geom_type == "Polygon"]) if
                                   any(p.geom_type == "Polygon" for p in getattr(x, "geoms", [])) else None)
    return g[g.geometry.notna() & ~g.geometry.is_empty]


def ring_z(geom):
    z = np.array(geom.exterior.coords)[:, 2] if geom.geom_type == "Polygon" else np.concatenate(
        [np.array(p.exterior.coords)[:, 2] for p in geom.geoms])
    return float(z.min()), float(z.max())


def main():
    muni = gpd.read_file(BASE, layer="municipality").union_all()
    uv = gpd.read_file(BASE, layer="dbgt_un_vol")
    ed3 = gpd.read_file(BASE, layer="dbgt_edificio_3d")
    em3 = gpd.read_file(BASE, layer="dbgt_edificio_minore_3d")
    t_ed = pyogrio.read_dataframe(BASE, layer="dbgt_tab_edifc", read_geometry=False)
    t_uso = pyogrio.read_dataframe(BASE, layer="dbgt_tab_edifc_edifc_uso", read_geometry=False)
    t_nome = pyogrio.read_dataframe(BASE, layer="dbgt_tab_edifc_edifc_nome_t", read_geometry=False)
    t_em = pyogrio.read_dataframe(BASE, layer="dbgt_tab_edi_min", read_geometry=False)

    # Parent buildings (EDIFC): 3D base ring -> ground elevation at the line of detachment from the ground
    zz = np.array([ring_z(g) for g in ed3.geometry])
    ed3["ground_z_min"], ed3["ground_z_max"] = zz[:, 0], zz[:, 1]
    ed = ed3.merge(t_ed, left_on="CLASSREF", right_on="CLASSID", how="left")
    uso = t_uso.groupby("CLASSREF").EDIFC_USO.agg(lambda s: ";".join(sorted(set(s))))
    nome = t_nome.groupby("CLASSREF").NOME.first()
    ed["uso"] = ed.CLASSREF.map(uso); ed["nome"] = ed.CLASSREF.map(nome)
    ed["tipologia"] = ed.EDIFC_TY.map(EDIFC_TY); ed["stato"] = ed.EDIFC_STAT.map(EDIFC_STAT)
    ed = clean(ed)
    ed.drop_duplicates("CLASSREF")[["CLASSREF", "tipologia", "stato", "uso", "nome", "ground_z_min", "ground_z_max",
                                     "DATA_AGG", "COD_ISTAT", "geometry"]].to_file(OUT, layer="buildings_dbgt", driver="GPKG")
    edi = ed.drop_duplicates("CLASSREF").set_index("CLASSREF")

    # Volumetric units -> primary footprints
    zu = np.array([ring_z(g) for g in uv.geometry]); uv["base_z_min"], uv["base_z_max"] = zu[:, 0], zu[:, 1]
    uv = clean(uv)
    f1 = gpd.GeoDataFrame({
        "footprint_id": "UV_" + uv.CLASSID,
        "source": "DBGT2020_UN_VOL",
        "source_id": uv.CLASSID,
        "parent_building_id": uv.CEDIUV,
        "dbgt_extrusion_z": uv.UN_VOL_QE.where(uv.UN_VOL_QE > -90),
        "dbgt_height_av": uv.UN_VOL_AV.where(uv.UN_VOL_AV > 0),
        "dbgt_base_z": uv.base_z_min,
        "dbgt_portion": uv.UN_VOL_POR.map(UN_VOL_POR),
        "source_date": uv.DATA_AGG.astype(str).str[:10],
        "cod_istat": uv.COD_ISTAT,
        "geom_valid_in": uv.geom_valid_in,
    }, geometry=uv.geometry.values, crs=CRS)
    f1["parent_ground_z"] = f1.parent_building_id.map(edi.ground_z_min)
    for c in ("tipologia", "stato", "uso", "nome"):
        f1[c] = f1.parent_building_id.map(edi[c])

    # Minor buildings (sheds, garages, greenhouses...) also own volumetric units: take parent attributes from EDI_MIN.
    ze = np.array([ring_z(g) for g in em3.geometry]); em3["base_z_min"] = ze[:, 0]
    em = em3.merge(t_em, left_on="CLASSREF", right_on="CLASSID", how="left").drop_duplicates("CLASSREF").set_index("CLASSREF")
    is_min = f1.parent_building_id.isin(em.index)
    f1.loc[is_min, "parent_ground_z"] = f1.parent_building_id[is_min].map(em.base_z_min)
    f1.loc[is_min, "tipologia"] = f1.parent_building_id[is_min].map(em.EDI_MIN_TY.map(EDI_MIN_TY))
    f1.loc[is_min, "stato"] = "esistente"
    f1["parent_class"] = np.where(is_min, "EDI_MIN", np.where(f1.parent_building_id.isin(edi.index), "EDIFC", "unlinked"))
    # Fallback: minor buildings without any volumetric unit become their own footprint
    em_left = clean(em3[~em3.CLASSREF.isin(f1.parent_building_id)].merge(t_em, left_on="CLASSREF", right_on="CLASSID", how="left"))
    f2 = gpd.GeoDataFrame({
        "footprint_id": "EM_" + em_left.CLASSREF, "source": "DBGT2020_EDI_MIN", "source_id": em_left.CLASSREF,
        "parent_building_id": em_left.CLASSREF, "dbgt_extrusion_z": np.nan, "dbgt_height_av": np.nan,
        "dbgt_base_z": em_left.base_z_min, "dbgt_portion": "al suolo", "source_date": em_left.DATA_AGG.astype(str).str[:10],
        "cod_istat": em_left.COD_ISTAT, "geom_valid_in": em_left.geom_valid_in, "parent_ground_z": em_left.base_z_min,
        "tipologia": em_left.EDI_MIN_TY.map(EDI_MIN_TY), "stato": "esistente", "uso": None, "nome": None,
        "parent_class": "EDI_MIN",
    }, geometry=em_left.geometry.values, crs=CRS)

    dbgt = pd.concat([f1, f2], ignore_index=True)
    # Exclude underground units (no visible volume) from the 3D model but keep them in the table.
    dbgt["underground"] = dbgt.dbgt_portion.eq("sotterranea")

    # OSM supplementary footprints: keep those with < 20 % of their area covered by DBGT
    osm = clean(gpd.read_file(BASE, layer="osm_buildings"))
    dunion = dbgt.union_all()
    cov = osm.geometry.intersection(dunion).area / osm.area
    osm["dbgt_overlap_ratio"] = cov
    osm_un = osm[(cov < 0.2) & (osm.area >= 6)]
    osm_un.to_file(OUT, layer="osm_unmatched", driver="GPKG")
    f3 = gpd.GeoDataFrame({
        "footprint_id": "OSM_" + osm_un.osm_ref.astype(str), "source": "OSM", "source_id": osm_un.osm_ref.astype(str),
        "parent_building_id": "OSM_" + osm_un.osm_ref.astype(str), "source_date": None, "cod_istat": ISTAT,
        "geom_valid_in": osm_un.geom_valid_in, "tipologia": "osm:" + osm_un.building.astype(str), "stato": "esistente",
        "nome": osm_un["name"], "underground": False,
    }, geometry=osm_un.geometry.values, crs=CRS)
    fp = pd.concat([dbgt, f3], ignore_index=True)
    fp = gpd.GeoDataFrame(fp, geometry="geometry", crs=CRS)

    # Clip to the official municipal boundary (centroid rule: DBGT tiles extend past the limit)
    fp["in_municipality"] = fp.geometry.representative_point().within(muni)
    fp = fp[fp.in_municipality].drop(columns="in_municipality")
    fp["footprint_area_m2"] = fp.area.round(2)
    fp["perimeter_m"] = fp.length.round(2)

    # Duplicate / overlap QC among DBGT footprints (UN_VOL may legitimately stack: portico + upper unit)
    sj = gpd.sjoin(fp[["footprint_id", "geometry"]], fp[["footprint_id", "geometry"]], predicate="intersects")
    sj = sj[sj.footprint_id_left < sj.footprint_id_right]
    gl = fp.set_index("footprint_id").geometry
    sj["overlap_m2"] = [gl[a].intersection(gl[b]).area for a, b in zip(sj.footprint_id_left, sj.footprint_id_right)]
    ov = sj[sj.overlap_m2 > 1.0][["footprint_id_left", "footprint_id_right", "overlap_m2"]]
    ov["iou"] = [r.overlap_m2 / gl[r.footprint_id_left].union(gl[r.footprint_id_right]).area for r in ov.itertuples()]
    dup = ov[ov.iou > 0.95]
    pd.DataFrame(ov).to_csv(INTER / "qc_overlaps.csv", index=False)
    # Exact duplicates (IoU > 0.95): drop the later id
    fp = fp[~fp.footprint_id.isin(set(dup.footprint_id_right))]
    fp.to_file(OUT, layer="footprints", driver="GPKG")
    print(fp.source.value_counts().to_string())
    print(f"overlaps>1m2: {len(ov)}  near-duplicates removed: {dup.footprint_id_right.nunique()}  osm_total_in_bbox: {len(osm)}  osm_unmatched: {len(osm_un)}")


if __name__ == "__main__":
    main()
