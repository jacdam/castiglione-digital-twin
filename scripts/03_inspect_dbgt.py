"""Inspect key DBGT 2020 layers: geometry type, dimensionality (Z), CRS, fields and populated values."""
import sys, pyogrio, geopandas as gpd, numpy as np
from pathlib import Path
D = Path("data/extracted/dbgt2020/Castiglione in Teverina")
layers = sys.argv[1:] or ["UN_VOL","EDIFC_CR_EDF_IS","EDIFC_CR_EDF_ME","EDI_MIN_CR_EDF_IS","EDI_MIN_CR_EDF_ME","ELE_CP","PT_QUO","CV_LIV","LIM_COM","AR_STR","EL_STR"]
for l in layers:
    p = D/f"{l}.shp"
    info = pyogrio.read_info(p)
    g = gpd.read_file(p)
    hasz = g.geometry.has_z.mean() if len(g) else 0
    print(f"\n### {l}: n={len(g)} geom={info['geometry_type']} crs={g.crs.to_epsg() if g.crs else None} hasZ={hasz:.2f}")
    for c in g.columns:
        if c=="geometry": continue
        s = g[c]; nn = s.notna() & (s.astype(str).str.strip()!="")
        ex = s[nn].astype(str).value_counts().head(5).to_dict()
        print(f"  {c:12s} {str(s.dtype):8s} filled={nn.mean():.2f} {ex}")
    if hasz and len(g):
        zs = np.concatenate([np.array(geom.exterior.coords)[:,2] if geom.geom_type=='Polygon' else np.array(geom.geoms[0].exterior.coords)[:,2] if geom.geom_type=='MultiPolygon' else np.array(geom.coords)[:,2] if geom.geom_type in('Point','LineString') else np.array([]) for geom in g.geometry.head(500)])
        print(f"  Z range sample: {zs.min():.2f}..{zs.max():.2f}")
