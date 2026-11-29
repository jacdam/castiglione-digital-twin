"""10 — Street names for the DBGT road network.

Sources (both cross-checked; neither is complete on its own):
  * ANNCSU (Agenzia Entrate / ISTAT national address register, open data, Lazio CSV): 2,020 house numbers on
    98 official street names. 1,838 of them carry placeholder coordinates (two 5 m cells shared by many streets),
    so only the 182 genuinely geolocated house numbers are used; the full street list is kept for search.
  * OSM highway names inside the municipality (6 named ways).
Method: DBGT road-element centrelines (EL_STR + EL_VMS) are merged into street "strokes" (continuous segments
meeting at <= 35° deflection). Each geolocated house number votes for its nearest stroke (≤ 35 m); OSM ways vote
by overlap length. A stroke takes the majority name. Unnamed strokes stay unnamed (never invented).
Outputs: data/processed/castiglione_streets.gpkg, outputs/map/labels.json, outputs/map/streets_index.json
"""
import sys, json, re, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, pandas as pd, geopandas as gpd, shapely, pyogrio
from shapely.geometry import LineString, MultiLineString
import warnings; warnings.filterwarnings("ignore")

O = json.loads((OUTPUTS / "origin.json").read_text())
OX, OY, OZ = O["origin_x"], O["origin_y"], O["origin_z"]


def title_it(s):
    small = {"di", "del", "della", "dei", "delle", "dell'", "degli", "e", "da", "a", "al", "san", "d'"}
    out = []
    for i, w in enumerate(s.lower().split()):
        if i and w in small - {"san"}:
            out.append(w)
        elif w.startswith("dell'") or w.startswith("d'"):
            p, r = w.split("'", 1); out.append(p + "'" + r.capitalize())
        else:
            out.append(w.capitalize())
    return " ".join(out).replace("Liberta'", "Libertà").replace("Localita'", "Località")


def anncsu():
    z = zipfile.ZipFile(RAW / "anncsu" / "INDIR_LAZI.zip")
    df = pd.read_csv(z.open(z.namelist()[0]), sep=";", dtype=str, encoding="latin-1")
    df = df[df.CODICE_ISTAT == ISTAT].copy()
    for c in ("COORD_X_COMUNE", "COORD_Y_COMUNE"):
        df[c] = pd.to_numeric(df[c].str.replace(",", "."), errors="coerce")
    g = gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df.COORD_X_COMUNE, df.COORD_Y_COMUNE), crs=4326).to_crs(CRS)
    g["cell"] = [(round(p.x / 5), round(p.y / 5)) for p in g.geometry]
    g["placeholder"] = g.cell.map(g.groupby("cell").ODONIMO.nunique()) >= 3
    g["name"] = g.ODONIMO.map(title_it)
    return g


def strokes(lines, max_deflect=35):
    """Greedy stroke building on line endpoints (rounded 0.5 m)."""
    segs = [np.asarray(l.coords)[:, :2] for l in lines]
    key = lambda p: (round(p[0] * 2), round(p[1] * 2))
    ends = {}
    for i, s in enumerate(segs):
        ends.setdefault(key(s[0]), []).append((i, 0)); ends.setdefault(key(s[-1]), []).append((i, 1))
    used = np.zeros(len(segs), bool); out = []

    def direction(s, at_end):
        a, b = (s[-2], s[-1]) if at_end else (s[1], s[0])
        d = b - a; n = np.hypot(*d); return d / n if n else d

    for i in np.argsort([-len(s) for s in segs]):
        if used[i]: continue
        used[i] = True; chain = segs[i].copy()
        for forward in (True, False):
            while True:
                tip = chain[-1] if forward else chain[0]
                dout = direction(chain, forward)
                best, bang = None, max_deflect
                for j, side in ends.get(key(tip), []):
                    if used[j]: continue
                    s = segs[j] if side == 0 else segs[j][::-1]
                    din = (s[1] - s[0]) / max(np.hypot(*(s[1] - s[0])), 1e-9)
                    ang = np.degrees(np.arccos(np.clip(np.dot(dout, din), -1, 1)))
                    if ang < bang: best, bang = (j, s), ang
                if best is None: break
                j, s = best; used[j] = True
                chain = np.vstack([chain, s[1:]]) if forward else np.vstack([s[::-1][:-1], chain])
        out.append(LineString(chain))
    return out


def main():
    D = DBGT_DIR
    mu = gpd.read_file(INTER / "base.gpkg", layer="municipality").union_all()
    e = gpd.read_file(D / "EL_STR_EL_STR_TRA_SG.shp")
    e["kind"] = np.where(e.EL_STR_FON.astype(str) == "02", "strada sterrata", "strada")
    v = gpd.read_file(D / "EL_VMS_EL_VMS_TRA_SG.shp"); v["kind"] = "sentiero/carrareccia"
    net = pd.concat([e[["kind", "geometry"]], v[["kind", "geometry"]]], ignore_index=True)
    net = net[net.geometry.notna()]
    rows = []
    for kind, grp in net.groupby("kind"):
        lines = [shapely.force_2d(p) for g in grp.geometry for p in getattr(g, "geoms", [g]) if p.length > 0.5]
        for s in strokes(lines):
            rows.append({"kind": kind, "geometry": s})
    st = gpd.GeoDataFrame(rows, crs=CRS)
    st = st[st.intersects(mu)].reset_index(drop=True)
    st["stroke_id"] = np.arange(len(st))

    votes = []
    a = anncsu()
    good = a[~a.placeholder]
    j = gpd.sjoin_nearest(good[["name", "geometry"]], st[["stroke_id", "geometry"]], distance_col="d", max_distance=35)
    for r in j.itertuples(): votes.append((r.stroke_id, r.name, 1.0, "ANNCSU"))
    pbf = RAW / "osm" / "centro-latest.osm.pbf"
    hw = pyogrio.read_dataframe(pbf, layer="lines", bbox=tuple(gpd.GeoSeries([mu], crs=CRS).to_crs(4326).total_bounds), columns=["name", "highway"])
    hw = hw[hw.highway.notna() & hw["name"].notna()].set_crs(4326, allow_override=True).to_crs(CRS)
    hw = hw[hw.intersects(mu.buffer(50))]
    for r in hw.itertuples():
        buf = r.geometry.buffer(12)
        for k in st.sindex.query(buf, predicate="intersects"):
            ov = st.geometry.iat[k].intersection(buf).length
            if ov > 0.5 * min(st.geometry.iat[k].length, r.geometry.length) or ov > 80:
                votes.append((k, r.name, ov / 20.0, "OSM"))
    V = pd.DataFrame(votes, columns=["stroke_id", "name", "w", "src"])
    agg = V.groupby(["stroke_id", "name"]).agg(w=("w", "sum"), src=("src", lambda s: "+".join(sorted(set(s))))).reset_index()
    best = agg.sort_values("w").drop_duplicates("stroke_id", keep="last").set_index("stroke_id")
    st["name"] = st.stroke_id.map(best.name)
    st["name_source"] = st.stroke_id.map(best.src)
    st["length_m"] = st.length.round(1)
    st.to_file(PROCESSED / "castiglione_streets.gpkg", layer="streets", driver="GPKG")
    a.drop(columns=["cell"]).to_file(PROCESSED / "castiglione_streets.gpkg", layer="anncsu_civici", driver="GPKG")

    # terrain sampler from the map chunks
    M = json.loads((OUTPUTS / "map" / "manifest.json").read_text())
    grids = {}
    for c in M["chunks"]:
        H = np.fromfile(OUTPUTS / "map" / "terrain" / f"{c['id']}.f32", dtype="<f4").reshape(c["n"], c["n"])
        grids[(c["cx"], c["cy"])] = (c, H)

    def gz(E, N):
        k = (int(np.floor(E / 500)), int(np.floor(N / 500)))
        if k not in grids: return 0.0
        c, H = grids[k]; j_ = int(np.clip(round((E - c["e0"]) / c["step"]), 0, c["n"] - 1)); i_ = int(np.clip(round((c["n0"] + 500 - N) / c["step"]), 0, c["n"] - 1))
        return float(H[i_, j_])

    labels, index = [], {}
    named = st[st.name.notna()]
    for name, grp in named.groupby("name"):
        geom = shapely.line_merge(shapely.unary_union(grp.geometry.values))
        parts = sorted(getattr(geom, "geoms", [geom]), key=lambda g: -g.length)
        for g in parts[:4]:
            if g.length < 25: continue
            fs = [0.5] if g.length < 500 else list(np.arange(200, g.length, 450) / g.length)
            for f in fs:
                p = g.interpolate(f, normalized=True)
                a_ = g.interpolate(max(f * g.length - 6, 0)); b_ = g.interpolate(min(f * g.length + 6, g.length))
                labels.append({"name": name, "x": p.x - OX, "y": gz(p.x, p.y) + 2.5, "z": -(p.y - OY),
                               "angle": float(np.degrees(np.arctan2(b_.y - a_.y, b_.x - a_.x))),
                               "kind": "piazza" if re.match(r"(?i)(piazza|largo|piazzale)", name) else "strada"})
        p = parts[0].interpolate(0.5, normalized=True)
        index[name] = {"name": name, "cat": "piazza" if re.match(r"(?i)(piazza|largo)", name) else "via", "x": p.x - OX, "z": -(p.y - OY), "source": "DBGT+" + grp.name_source.iloc[0]}
    # Streets/squares known only from ANNCSU with placeholder coordinates: list them without inventing a position
    for nm in sorted(set(a.name) - set(index)):
        gg = good[good.name == nm]
        if len(gg):
            c = gg.geometry.union_all().centroid
            index[nm] = {"name": nm, "cat": "piazza" if re.match(r"(?i)(piazza|largo)", nm) else "via", "x": c.x - OX, "z": -(c.y - OY), "source": "ANNCSU civico"}
        else:
            index[nm] = {"name": nm, "cat": "via (posizione non disponibile)", "x": None, "z": None, "source": "ANNCSU (coordinate segnaposto)"}
    (OUTPUTS / "map" / "labels.json").write_text(json.dumps(labels, ensure_ascii=False))
    (OUTPUTS / "map" / "streets_index.json").write_text(json.dumps(sorted(index.values(), key=lambda d: d["name"]), ensure_ascii=False, indent=1))
    tot = st.length.sum(); nm_len = named.length.sum()
    print(f"strokes {len(st)}  named {len(named)} ({nm_len/1000:.1f} of {tot/1000:.1f} km = {100*nm_len/tot:.0f}%)  "
          f"names {named.name.nunique()}  labels {len(labels)}  index {len(index)} "
          f"(positioned {sum(1 for v in index.values() if v['x'] is not None)})")
    print("ANNCSU: civici", len(a), "geolocated", len(good), "streets", a.name.nunique())


if __name__ == "__main__":
    main()
