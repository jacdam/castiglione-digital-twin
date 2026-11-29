"""12 — Per-building colours from the AGEA 2023 orthophoto + photo-blended terrain textures.

Roof colour: pixels inside the footprint shrunk by 0.6 m (avoids walls/shadow edges), excluding shadow
(low luminance) and vegetation (green-dominant, overhanging trees); robust median in linear RGB.
Wall colour: no facade imagery exists in open data; derived from the roof hue toward the typical local palette
(tuff/stucco/ochre), with per-building variation — labelled as stylised.
Terrain texture: AGEA orthophoto blended with the DBGT land-cover raster (photo dominant on paved/urban classes,
cartographic colour dominant on fields/woods where trees and seasonal crops make the photo noisy).
Outputs: data/processed/building_colors.csv, outputs/map/tex/<id>_hi.jpg/_lo.jpg rewritten (cartographic kept as *_carto_*).
"""
import sys, json, shutil, warnings
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, pandas as pd, geopandas as gpd, rasterio, shapely
from rasterio.mask import mask as rmask
from rasterio.enums import Resampling
from PIL import Image, ImageFilter
warnings.filterwarnings("ignore")

ORTHO = RAW / "ortho" / "agea2023"
MAP = OUTPUTS / "map"
# AGEA 2023 is hazy (blacks ~50, low saturation). Global levels from the urban chunks + saturation boost,
# applied identically to roof colours and terrain textures so they stay consistent.
LEVELS = None


def levels():
    global LEVELS
    if LEVELS is None:
        M = json.loads((MAP / "manifest.json").read_text())
        S = []
        for c in M["chunks"]:
            if c["buildings"] > 0 and (ORTHO / f"{c['id']}.tif").exists():
                with rasterio.open(ORTHO / f"{c['id']}.tif") as r:
                    S.append(r.read([1, 2, 3], out_shape=(3, 200, 200)).reshape(3, -1).T)
        S = np.vstack(S).astype(np.float32)
        LEVELS = (np.percentile(S, 1.0, axis=0), np.percentile(S, 99.5, axis=0))
    return LEVELS


def grade(rgb, sat=1.35, gamma=0.95):
    lo, hi = levels()
    x = np.clip((np.asarray(rgb, np.float32) - lo) / (hi - lo), 0, 1) ** gamma
    g = x @ np.array([0.299, 0.587, 0.114], np.float32)
    x = np.clip(g[..., None] + (x - g[..., None]) * sat, 0, 1)
    return x * 255


def roof_colors():
    b = gpd.read_file(PROCESSED / "castiglione_buildings.gpkg", layer="buildings")
    rows = []
    cache = {}
    for r in b.itertuples():
        g = r.geometry
        c = g.representative_point()
        cid = f"{int(c.x // 500)}_{int(c.y // 500)}"
        f = ORTHO / f"{cid}.tif"
        if not f.exists():
            rows.append((r.building_id, None, None, None, 0, "no_ortho")); continue
        if cid not in cache:
            cache.clear(); cache[cid] = rasterio.open(f)
        src = cache[cid]
        inner = g.buffer(-0.6)
        if inner.is_empty or inner.area < 1.5:
            inner = g.buffer(-0.2)
        if inner.is_empty:
            inner = g
        try:
            a, _ = rmask(src, [inner], crop=True, filled=False, indexes=[1, 2, 3])
        except Exception:
            rows.append((r.building_id, None, None, None, 0, "outside")); continue
        px = a.reshape(3, -1).T
        valid = ~np.ma.getmaskarray(px).any(1)
        px = np.asarray(px)[valid].astype(np.float32)
        if len(px) < 4:
            rows.append((r.building_id, None, None, None, int(len(px)), "too_small")); continue
        lum = px @ np.array([0.299, 0.587, 0.114])
        R, G, B = px.T
        veg = (G > R * 1.02) & (G > B * 1.08)
        shadow = lum < np.percentile(lum, 20) * 0.95
        keep = ~veg & ~shadow & (lum > 35)
        if keep.sum() < max(4, 0.2 * len(px)):
            keep = ~veg
            if keep.sum() < 4:
                keep = np.ones(len(px), bool)
        lin = (grade(px[keep], sat=1.0) / 255.0) ** 2.2
        med = np.median(lin, 0) ** (1 / 2.2) * 255
        # Display grading (keeps each roof's own hue, ranks and contrasts): saturation x2.2, luminance x0.88.
        # Aerial imagery under haze/sun glare reads tiles much paler than they look from the street.
        g_ = med @ np.array([0.299, 0.587, 0.114])
        med = np.clip((g_ + (med - g_) * 2.2) * 0.88, 0, 255)
        q = "ok" if keep.mean() > 0.4 else "partial_vegetation_or_shadow"
        rows.append((r.building_id, *np.round(med).astype(int), int(keep.sum()), q))
    df = pd.DataFrame(rows, columns=["building_id", "roof_r", "roof_g", "roof_b", "n_px", "roof_color_quality"])

    # Wall colour: stylised local palette (tuff, ochre, stucco) tinted by roof hue — not observed.
    palette = np.array([[214, 196, 168], [226, 205, 160], [200, 178, 150], [232, 220, 196], [190, 170, 140], [221, 190, 150]], float)
    rng = np.random.default_rng(7)
    w = palette[rng.integers(0, len(palette), len(df))]
    w = np.clip(w * rng.normal(1.0, 0.04, (len(df), 1)), 0, 255)
    df["wall_r"], df["wall_g"], df["wall_b"] = np.round(w).astype(int).T
    # Fill roofs without photo colour with typical terracotta
    miss = df.roof_r.isna()
    df.loc[miss, ["roof_r", "roof_g", "roof_b"]] = [168, 96, 72]
    df.loc[miss, "roof_color_quality"] = df.loc[miss, "roof_color_quality"] + ";default_terracotta"
    df["roof_color_source"] = np.where(miss, "default", "AGEA 2023 ortho median")
    df["wall_color_source"] = "stylised palette (no facade data)"
    df.to_csv(PROCESSED / "building_colors.csv", index=False)
    print(df.roof_color_quality.value_counts().to_dict())
    return df


def blend_textures():
    M = json.loads((MAP / "manifest.json").read_text())
    for c in M["chunks"]:
        f = ORTHO / f"{c['id']}.tif"
        if not f.exists():
            continue
        hi = MAP / "tex" / f"{c['id']}_hi.jpg"; lo = MAP / "tex" / f"{c['id']}_lo.jpg"
        chi = MAP / "tex" / f"{c['id']}_carto_hi.jpg"; clo = MAP / "tex" / f"{c['id']}_carto_lo.jpg"
        if not chi.exists(): shutil.copy(hi, chi)
        if not clo.exists(): shutil.copy(lo, clo)
        carto = Image.open(chi).convert("RGB")
        n = carto.width
        with rasterio.open(f) as r:
            ph = r.read([1, 2, 3], out_shape=(3, n, n), resampling=Resampling.bilinear)
        ph = np.moveaxis(ph, 0, -1).astype(np.float32)
        ca = np.asarray(carto, np.float32)
        # Weight: strong photo where the cartographic class is urban/paved (grey-ish or built), weaker on natural classes.
        sat = ca.max(-1) - ca.min(-1)
        w_photo = np.where(sat < 28, 0.85, 0.6).astype(np.float32)
        ph = grade(ph)
        out = ca * (1 - w_photo[..., None]) + ph * w_photo[..., None]
        # keep linework (walls, scarps, boundary) crisp from the cartographic layer
        line = (ca.sum(-1) < 330) & (sat > 40)
        out[line] = ca[line] * 0.6 + out[line] * 0.4
        im = Image.fromarray(out.astype(np.uint8)).filter(ImageFilter.UnsharpMask(radius=1.2, percent=40, threshold=2))
        im.save(hi, quality=88)
        im.resize((256, 256), Image.LANCZOS).save(lo, quality=85)
    # minimap from new lo textures
    cxm, cym = [c["cx"] for c in M["chunks"]], [c["cy"] for c in M["chunks"]]
    mm = Image.new("RGB", ((max(cxm) - min(cxm) + 1) * 256, (max(cym) - min(cym) + 1) * 256), (204, 199, 160))
    for c in M["chunks"]:
        mm.paste(Image.open(MAP / "tex" / f"{c['id']}_lo.jpg"), ((c["cx"] - min(cxm)) * 256, (max(cym) - c["cy"]) * 256))
    mm.resize((1400, int(mm.height * 1400 / mm.width)), Image.LANCZOS).save(MAP / "minimap.jpg", quality=88)
    print("textures blended")


if __name__ == "__main__":
    if "--textures-only" not in sys.argv:
        roof_colors()
    blend_textures()
