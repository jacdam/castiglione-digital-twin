"""02 — Extract archives and normalise base layers to EPSG:25833 GeoPackages (data/intermediate)."""
import sys, zipfile, re, glob
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import geopandas as gpd, pandas as pd, pyogrio
from shapely.geometry import Polygon, MultiPolygon, box
from shapely import force_2d, make_valid

GPKG = INTER / "base.gpkg"


def extract():
    z = RAW / "dbgt2020" / "Castiglione_in_Teverina_DBGT2020_SHP.zip"
    if not DBGT_DIR.exists():
        zipfile.ZipFile(z).extractall(EXTRACTED / "dbgt2020")


def boundary():
    b = gpd.read_file(RAW / "boundary" / f"lazio_limiti_comunali_{ISTAT}.json").to_crs(CRS)
    b = b[["comune_ist", "comune_bel", "comune_nom", "geometry"]]
    b["area_km2"] = b.area / 1e6
    b.to_file(GPKG, layer="municipality", driver="GPKG")
    return b


def dbgt_layers():
    keep = {"UN_VOL": "dbgt_un_vol", "EDIFC_CR_EDF_IS": "dbgt_edificio_3d", "EDIFC_CR_EDF_ME": "dbgt_edificio_2d",
            "EDI_MIN_CR_EDF_IS": "dbgt_edificio_minore_3d", "ELE_CP": "dbgt_elemento_copertura",
            "PT_QUO": "dbgt_punti_quotati", "CV_LIV": "dbgt_curve_livello", "EL_STR": "dbgt_elementi_stradali",
            "AR_STR": "dbgt_aree_stradali", "EL_VMS": "dbgt_viabilita_mista", "BRK_LN": "dbgt_breaklines"}
    for shp, lyr in keep.items():
        g = gpd.read_file(DBGT_DIR / f"{shp}.shp")
        if g.crs is None or g.crs.to_epsg() != 25833:
            g = g.to_crs(CRS)
        pyogrio.write_dataframe(g, GPKG, layer=lyr, driver="GPKG")
    # Region-wide attribute tables: keep only rows referenced locally
    ids = set(gpd.read_file(DBGT_DIR / "EDIFC_CR_EDF_IS.shp").CLASSREF) | set(
        gpd.read_file(DBGT_DIR / "EDI_MIN_CR_EDF_IS.shp").CLASSREF)
    for t in ("EDIFC", "EDIFC_EDIFC_USO", "EDIFC_EDIFC_NOME_T", "EDI_MIN"):
        df = pyogrio.read_dataframe(DBGT_DIR / f"{t}.dbf", read_geometry=False)
        key = "CLASSID" if "CLASSID" in df.columns else "CLASSREF"
        df = df[df[key].isin(ids)]
        pyogrio.write_dataframe(gpd.GeoDataFrame(df), GPKG, layer=f"dbgt_tab_{t.lower()}", driver="GPKG")
        print(t, len(df))


def osm(muni):
    pbf = RAW / "osm" / "centro-latest.osm.pbf"
    bb = tuple(muni.to_crs(4326).total_bounds)
    g = pyogrio.read_dataframe(pbf, layer="multipolygons", bbox=bb,
                               where="building IS NOT NULL", columns=["osm_id", "osm_way_id", "building", "name", "other_tags"])
    g = g.set_crs(4326, allow_override=True).to_crs(CRS)

    def tag(s, k):
        if not isinstance(s, str): return None
        m = re.search(r'"%s"=>"([^"]*)"' % re.escape(k), s)
        return m.group(1) if m else None
    for k in ("building:levels", "height", "roof:shape", "roof:height", "roof:levels", "min_height", "building:min_level", "start_date"):
        g[k.replace(":", "_")] = g.other_tags.map(lambda s: tag(s, k))
    g["osm_ref"] = g.osm_id.where(g.osm_id.notna(), "w" + g.osm_way_id.astype(str))
    g = g[g.intersects(muni.union_all())]
    pyogrio.write_dataframe(g.drop(columns="other_tags"), GPKG, layer="osm_buildings", driver="GPKG")
    print("osm buildings", len(g))


def cadastre(muni):
    frames = []
    for f in sorted(glob.glob(str(RAW / "cadastre" / "tiles" / "*.gml"))):
        try:
            g = pyogrio.read_dataframe(f)
        except Exception as ex:
            print("skip", f, ex); continue
        if len(g): frames.append(g)
    g = pd.concat(frames, ignore_index=True)
    g = gpd.GeoDataFrame(g, geometry="geometry")
    if g.crs is None: g = g.set_crs(6706)
    # GML 3.2 with EPSG:6706 urn -> lat/lon axis order; GDAL honours it. Verify via bounds sanity.
    if g.total_bounds[0] > 40:
        g["geometry"] = g.geometry.map(lambda geom: __import__("shapely").ops.transform(lambda x, y: (y, x), geom))
    g = g.to_crs(CRS)
    idc = next(c for c in g.columns if c.lower() == "nationalcadastralreference")
    g = g.drop_duplicates(subset=idc)
    g = g[g[[c for c in g.columns if c.lower() == "administrativeunit"][0]] == BELFIORE]
    g = g[[idc, "geometry"]].rename(columns={idc: "cadastral_ref"})
    g["foglio"] = g.cadastral_ref.str.slice(5, 9)
    pyogrio.write_dataframe(g, GPKG, layer="cadastre_parcels", driver="GPKG")
    print("cadastral parcels", len(g))


if __name__ == "__main__":
    extract()
    m = boundary()
    print("municipality km2", round(float(m.area_km2.iloc[0]), 2))
    dbgt_layers()
    osm(m)
    if "--no-cadastre" not in sys.argv: cadastre(m)
