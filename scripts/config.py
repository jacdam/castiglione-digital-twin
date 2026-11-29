"""Shared configuration for the Castiglione in Teverina digital twin pipeline."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
EXTRACTED = ROOT / "data" / "extracted"
INTER = ROOT / "data" / "intermediate"
PROCESSED = ROOT / "data" / "processed"
OUTPUTS = ROOT / "outputs"
REPORTS = ROOT / "reports"
for p in (RAW, EXTRACTED, INTER, PROCESSED, OUTPUTS, REPORTS):
    p.mkdir(parents=True, exist_ok=True)

ISTAT = "056018"
BELFIORE = "C315"
NAME = "Castiglione in Teverina"

# Working CRS: ETRS89 / UTM 33N — native CRS of DBGT 2020. Heights are orthometric (Italian
# national datum, Genova 1942 / Italia 1955 levelling, IGM geoid) for DBGT and the national LiDAR.
CRS = "EPSG:25833"
BBOX_WGS84 = (12.1356711, 42.6279934, 12.2289964, 42.6765455)  # W,S,E,N (cadastre metadata)

DBGT_DIR = EXTRACTED / "dbgt2020" / NAME
LAZIO_FB = "https://geoportale.regione.lazio.it/cartografia"
LAZIO_WFS = "https://geoportale.regione.lazio.it/geoserver/ows"
ADE_WFS = "https://wfs.cartografia.agenziaentrate.gov.it/inspire/wfs/owfs01.php"
PCN_LIDAR_REST = "http://www.pcn.minambiente.it/arcgis/rest/services/dtm/LiDAR_Lazio/MapServer"
GEOFABRIK_CENTRO = "https://download.geofabrik.de/europe/italy/centro-latest.osm.pbf"
COPDEM_URL = ("https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_N42_00_E012_00_DEM/"
              "Copernicus_DSM_COG_10_N42_00_E012_00_DEM.tif")
