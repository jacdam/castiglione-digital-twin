"""11 — Regione Lazio AGEA 2023 orthophoto (20 cm, RGB+NIR, open data) for the municipality.

The 39 GB Cloud-Optimized GeoTIFF is read remotely with HTTP range requests (GDAL /vsicurl/ + anonymous File
Browser token in the X-Auth header), so only the tiles covering each 500 m map chunk are transferred.
Per chunk: 0.25 m/px (2000 px) where there are buildings or paved roads, 1 m/px (500 px) elsewhere, read from the matching COG
overview. Saved as RGB+NIR GeoTIFF (JPEG) in data/raw/ortho/ — resumable/idempotent.
"""
import sys, os, json, time, requests, concurrent.futures as cf
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, rasterio
from rasterio.windows import from_bounds
from rasterio.enums import Resampling

NATIVE = "--native" in sys.argv   # 20 cm (survey native) instead of 25 cm for detection of thin road paint
OUT = RAW / "ortho" / ("agea2023_20cm" if NATIVE else "agea2023")
OUT.mkdir(parents=True, exist_ok=True)
URL = "/vsicurl/https://geoportale.regione.lazio.it/cartografia/api/raw/TMP/2023_AGEA_VISIBILE_COG.tif"


def env():
    tok = requests.post(f"{LAZIO_FB}/api/login", json={}, timeout=60).text
    return rasterio.Env(GDAL_HTTP_HEADERS=f"X-Auth: {tok}", CPL_VSIL_CURL_USE_HEAD="NO", GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                        GDAL_HTTP_MULTIRANGE="YES", GDAL_HTTP_MERGE_CONSECUTIVE_RANGES="YES", GDAL_CACHEMAX=512,
                        VSI_CACHE="TRUE", VSI_CACHE_SIZE=200_000_000, GDAL_HTTP_MAX_RETRY=5, GDAL_HTTP_RETRY_DELAY=3)


def fetch(c):
    dest = OUT / f"{c['id']}.tif"
    px = (2500 if c.get("hires") else 500) if NATIVE else (2000 if c.get("hires") else 500)
    if dest.exists():
        with rasterio.open(dest) as r:
            if r.width >= px:
                return c["id"], "skip"
    b = (c["e0"], c["n0"], c["e0"] + 500, c["n0"] + 500)
    with env():
        with rasterio.open(URL) as r:
            w = from_bounds(*b, transform=r.transform)
            a = r.read(window=w, out_shape=(r.count, px, px), resampling=Resampling.bilinear, boundless=True, fill_value=0)
    prof = dict(driver="GTiff", width=px, height=px, count=a.shape[0], dtype="uint8", crs=CRS,
                transform=rasterio.transform.from_bounds(*b, px, px), compress="JPEG", jpeg_quality=90, tiled=True,
                photometric="MINISBLACK" if a.shape[0] != 3 else "RGB")
    tmp = dest.with_suffix(".part.tif")
    with rasterio.open(tmp, "w", **prof) as d:
        d.write(a)
    tmp.rename(dest)
    return c["id"], f"{px}px"


def main():
    M = json.loads((OUTPUTS / "map" / "manifest.json").read_text())
    # 25 cm where there are buildings or paved roads (needed for car / road-marking detection), 1 m elsewhere
    import geopandas as gpd, shapely
    roads = shapely.union_all([shapely.force_2d(g) for l in ("AC_VEI", "AR_STR") for g in gpd.read_file(DBGT_DIR / f"{l}.shp").geometry])
    for c in M["chunks"]:
        c["hires"] = c["buildings"] > 0 or roads.intersection(shapely.box(c["e0"], c["n0"], c["e0"] + 500, c["n0"] + 500)).area > 200
    chunks = sorted(M["chunks"], key=lambda c: -c["buildings"])
    if NATIVE:
        chunks = [c for c in chunks if c["hires"]]
    if "--test" in sys.argv:
        chunks = chunks[:1]
    t0 = time.time(); n = 0
    with cf.ThreadPoolExecutor(int(os.environ.get("ORTHO_WORKERS", "4"))) as ex:
        for cid, st in ex.map(fetch, chunks):
            n += 1
            print(f"  {n}/{len(chunks)} {cid} {st}  {time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
