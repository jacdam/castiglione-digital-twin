"""01 — Idempotent download of all raw sources. Raw files are never modified after download."""
import json, sys, time, requests
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *

S = requests.Session()
S.headers["User-Agent"] = "castiglione-digital-twin/1.0 (open-data research)"


def get(url, dest: Path, **kw):
    if dest.exists() and dest.stat().st_size > 0:
        print(f"[skip] {dest.relative_to(ROOT)}")
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"[get ] {url}")
    with S.get(url, stream=True, timeout=600, **kw) as r:
        r.raise_for_status()
        tmp = dest.with_suffix(dest.suffix + ".part")
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
        tmp.rename(dest)
    return dest


def lazio_file(remote_path, dest):
    """Regione Lazio file repository (File Browser, anonymous 'noauth' token)."""
    tok = S.post(f"{LAZIO_FB}/api/login", json={}).text
    return get(f"{LAZIO_FB}/api/raw/{requests.utils.quote(remote_path)}", dest, headers={"X-Auth": tok})


def main():
    # A. DBGT 2020 municipal shapefile package + conceptual specification
    lazio_file(f"2020_DBGT_5K_SHP/{NAME}.zip", RAW / "dbgt2020" / "Castiglione_in_Teverina_DBGT2020_SHP.zip")
    get("https://geoportale.regione.lazio.it/api/v2/assets/100/link", RAW / "docs" / "DBGT_Lazio_specifica.pdf")

    # Official municipal boundary (DBGT class "Comune", Regione Lazio GeoServer WFS)
    get(f"{LAZIO_WFS}?service=WFS&version=2.0.0&request=GetFeature&typeNames=geonode:limiti_comunali"
        f"&outputFormat=application/json&srsName=EPSG:25833&CQL_FILTER=comune_ist=%27{ISTAT}%27",
        RAW / "boundary" / f"lazio_limiti_comunali_{ISTAT}.json")

    # D. OpenStreetMap — Geofabrik Centro extract (Overpass was overloaded/406 during discovery)
    get(GEOFABRIK_CENTRO, RAW / "osm" / "centro-latest.osm.pbf")

    # E. Copernicus DEM GLO-30 (DSM, 30 m) tile N42 E012 — public AWS bucket
    get(COPDEM_URL, RAW / "elevation" / "copernicus_glo30_N42_E012.tif")

    # B. Agenzia delle Entrate cadastral parcels (INSPIRE CP WFS), tiled by bbox
    # The service intermittently answers "Richiesta non valida" -> several passes, then quarter-tile fallback.
    w, s, e, n = BBOX_WGS84
    step = 0.01
    out = RAW / "cadastre" / "tiles"
    out.mkdir(parents=True, exist_ok=True)

    def fetch(y, x, st, dest):
        url = (f"{ADE_WFS}?SERVICE=WFS&VERSION=2.0.0&REQUEST=GetFeature&TYPENAMES=CP:CadastralParcel"
               f"&SRSNAME=urn:ogc:def:crs:EPSG::6706&COUNT=20000"
               f"&BBOX={y:.4f},{x:.4f},{y+st:.4f},{x+st:.4f},urn:ogc:def:crs:EPSG::6706")
        try:
            r = S.get(url, timeout=180); r.raise_for_status()
            if b"ExceptionReport" in r.content[:600]:
                return False
            dest.write_bytes(r.content); return True
        except Exception:
            return False

    tiles = []
    y = s - 0.002
    while y < n + 0.002:
        x = w - 0.002
        while x < e + 0.002:
            tiles.append((round(y, 3), round(x, 3))); x += step
        y += step
    for p in range(6):
        missing = [(y, x) for y, x in tiles if not (out / f"cp_{y:.3f}_{x:.3f}.gml").exists()
                   and not all((out / f"cp_{y:.3f}_{x:.3f}_q{q}.gml").exists() for q in range(4))]
        if not missing: break
        print(f"cadastre pass {p}: {len(missing)} tiles missing")
        for y, x in missing:
            if p < 3:
                fetch(y, x, step, out / f"cp_{y:.3f}_{x:.3f}.gml")
            else:
                for q, (dy, dx) in enumerate([(0, 0), (0, .005), (.005, 0), (.005, .005)]):
                    d = out / f"cp_{y:.3f}_{x:.3f}_q{q}.gml"
                    if not d.exists(): fetch(y + dy, x + dx, step / 2, d)
            time.sleep(1)
        time.sleep(10)
    print("cadastre files:", len(list(out.glob("*.gml"))))


if __name__ == "__main__":
    main()
