"""04 — Sample national LiDAR (MATTM/PCN, Regione Lazio 1 m DSM first, DSM last, DTM) inside every footprint.

Why point sampling: the PCN WCS publishes no coverages, WMS GetMap returns only stretched RGB, and the
ArcGIS REST export endpoint returns broken links. The REST `identify` operation does return the true float
pixel values of the three 1 m grids in a single request, so we sample a regular grid of interior points
(footprint buffered by -0.75 m to avoid boundary/mixed pixels). Results are cached in SQLite -> resumable.
"""
import sys, json, sqlite3, threading, time, concurrent.futures as cf
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, geopandas as gpd, requests
from shapely.geometry import Point
from shapely.prepared import prep

DB = INTER / "lidar_samples.sqlite"
MAXPTS = 16
LAYERS = {2: "dsm_first", 5: "dsm_last", 8: "dtm"}
local = threading.local()


def sess():
    if not hasattr(local, "s"):
        local.s = requests.Session(); local.s.headers["User-Agent"] = "castiglione-digital-twin/1.0"
    return local.s


def identify(x, y):
    # PCN service SR is WGS84/UTM33N (32633); ETRS89/UTM33N (25833) differs < 1 m -> treated as identical.
    p = dict(f="json", geometry=json.dumps({"x": x, "y": y}), geometryType="esriGeometryPoint", sr=32633,
             layers="all:2,5,8", tolerance=0, mapExtent=f"{x-50},{y-50},{x+50},{y+50}", imageDisplay="100,100,96",
             returnGeometry="false")
    for a in range(5):
        try:
            r = sess().get(f"{PCN_LIDAR_REST}/identify", params=p, timeout=60).json()
            out = {v: None for v in LAYERS.values()}
            for d in r.get("results", []):
                try:
                    val = float(d["value"])
                    out[LAYERS[d["layerId"]]] = val if -100 < val < 5000 else None
                except (ValueError, KeyError):
                    pass
            return out
        except Exception:
            time.sleep(2 * (a + 1))
    return {v: None for v in LAYERS.values()} | {"_failed": True}


def sample_points(geom, maxpts=MAXPTS):
    inner = geom.buffer(-0.75)
    if inner.is_empty or inner.area < 1:
        inner = geom.buffer(-0.25)
    if inner.is_empty:
        return [geom.representative_point()]
    step = max(1.0, np.sqrt(inner.area / maxpts))
    minx, miny, maxx, maxy = inner.bounds
    pg = prep(inner)
    pts = [Point(x, y) for x in np.arange(minx + step / 2, maxx, step) for y in np.arange(miny + step / 2, maxy, step)]
    pts = [p for p in pts if pg.contains(p)]
    if len(pts) > maxpts:
        pts = [pts[i] for i in np.linspace(0, len(pts) - 1, maxpts).astype(int)]
    return pts or [inner.representative_point()]


def main():
    fp = gpd.read_file(INTER / "footprints_unified.gpkg", layer="footprints")
    con = sqlite3.connect(DB, check_same_thread=False)
    con.execute("CREATE TABLE IF NOT EXISTS s (fid TEXT, x REAL, y REAL, dsm_first REAL, dsm_last REAL, dtm REAL, PRIMARY KEY(fid,x,y))")
    done = {r[0] for r in con.execute("SELECT DISTINCT fid FROM s")}
    jobs = [(r.footprint_id, round(p.x, 2), round(p.y, 2)) for r in fp.itertuples() if r.footprint_id not in done
            for p in sample_points(r.geometry)]
    print(f"footprints {len(fp)}, already sampled {len(done)}, points to query {len(jobs)}")
    lock = threading.Lock(); n = 0; t0 = time.time()

    def work(j):
        return j, identify(j[1], j[2])
    with cf.ThreadPoolExecutor(int(__import__("os").environ.get("LIDAR_WORKERS", "4"))) as ex:
        buf = []
        for j, v in ex.map(work, jobs):
            if v.get("_failed"):
                continue  # not cached -> retried on next run
            buf.append((*j, v["dsm_first"], v["dsm_last"], v["dtm"])); n += 1
            if len(buf) >= 200:
                with lock:
                    con.executemany("INSERT OR REPLACE INTO s VALUES (?,?,?,?,?,?)", buf); con.commit(); buf.clear()
                print(f"  {n}/{len(jobs)}  {n/(time.time()-t0):.1f} pt/s", flush=True)
        con.executemany("INSERT OR REPLACE INTO s VALUES (?,?,?,?,?,?)", buf); con.commit()
    print("done", n)


if __name__ == "__main__":
    main()
