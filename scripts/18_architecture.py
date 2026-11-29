"""18 — Architectural styling of buildings (stylised digital twin, positions/sizes from DBGT).

Per building (each volumetric unit = one glTF node named building_id, so selection still works):
  * Archetype from DBGT/OSM attributes:
      chiesa      DBGT EDIFC_USO 05 (luogo di culto) / OSM place_of_worship -> stone walls, tall arched windows on the
                  long sides, rose window + arched portal on the façade facing the nearest street, campanile on the
                  tallest unit, 35° tiled roof
      municipio   EDIFC_USO 0201 -> plastered walls, ground-floor arches, balcony+flag, clock under the eaves
      torre/rocca EDIFC_TY 07 torre / tipologia torre -> tuff stone, machicolation corbels + battlements
      rudere      EDIFC_TY 11 -> stone walls, battlements, no roof, few openings
      industriale EDIFC_USO 0801 -> corrugated light walls, band windows, sheet roof
      annesso     minor buildings / sheds -> plain, one door
      casa        everything else: 4 plaster colour families (tuff, ochre, pink, cream)
  * Facades: one UV-mapped wall material per archetype atlas (procedural textures made here); each wall face gets
    UVs in metres so windows repeat every ~3.2 m horizontally and every floor (levels from height/3 m).
    Ground floor on the facade nearest to a named street gets a portone (door tile); other ground-floor bays get
    windows with shutters (persiane). Short/blind walls (< 2.5 m or party walls touching another building) stay blind.
  * Roofs: gabled (07_mesh roof()) with a clay-tile (coppi) texture, UV along slope; flat roofs get a terrace finish.
  * Photo facades (user notes, data/annotations/overrides/photo_facades.json): the user's photo is projected
    orthographically on the outer walls of the selected buildings that face facing_az; sky replaced by facade colour.
Outputs: outputs/castiglione_buildings_styled.glb, outputs/map/tex_arch/*.jpg (atlas textures).
"""
import sys, json, importlib, warnings
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from config import *
import numpy as np, pandas as pd, geopandas as gpd, shapely, trimesh
from shapely.geometry import Polygon, MultiPolygon, Point, LineString
from PIL import Image, ImageDraw, ImageFilter
import terrain_sampler as TS
warnings.filterwarnings("ignore")

M07 = importlib.import_module("07_mesh")
import landmarks
TEX = OUTPUTS / "map" / "tex_arch"; TEX.mkdir(parents=True, exist_ok=True)
RNG = np.random.default_rng(5)
FLOOR = 3.0
BAY = 3.2

# ----------------------------------------------------------------------------------------- textures
def noise_img(w, h, amp, scale=1):
    s = RNG.normal(0, 1, (max(2, h // scale), max(2, w // scale))).astype(np.float32)
    return np.asarray(Image.fromarray(s).resize((w, h), Image.BICUBIC), np.float32) * amp


def plaster(w, h, rgb, rough=10, stone=False, rubble=False):
    a = np.ones((h, w, 3), np.float32) * np.array(rgb, np.float32)
    a += noise_img(w, h, rough, 1)[..., None] + noise_img(w, h, rough * 1.4, 16)[..., None]
    if rubble:   # irregular mixed-size stones with visible mortar
        a[:] = np.array(rgb, np.float32) * 1.08
        im = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)); d = ImageDraw.Draw(im)
        for _ in range(w * h // 260):
            x, y = RNG.integers(0, w), RNG.integers(0, h); rw, rh = RNG.integers(5, 16), RNG.integers(4, 10)
            sh = RNG.uniform(0.62, 1.12); c = tuple(int(min(255, v * sh)) for v in rgb)
            d.ellipse([x - rw, y - rh, x + rw, y + rh], fill=c)
        a = np.asarray(im, np.float32) + noise_img(w, h, rough, 1)[..., None]
        return a
    if stone:   # tuff blocks ~ 0.5 x 0.3 m
        bw, bh = w // 6, h // 10
        for j in range(0, h, bh):
            off = (j // bh) % 2 * bw // 2
            a[j:j + 2, :] *= 0.72
            for i in range(-off, w, bw):
                a[j:j + bh, max(i, 0):max(i, 0) + 2] *= 0.72
                a[j:j + bh, max(i, 0):i + bw] *= RNG.uniform(0.9, 1.08)
    return a


def _shade(c, k): return tuple(int(max(0, min(255, v * k))) for v in c)


def draw_window(img, x0, y0, x1, y1, shutters=True, arch=False, frame=(235, 230, 220), glass=(70, 85, 100), shut=(70, 105, 70),
                surround=None, box=False, rail=False, seed=0):
    """Window with stone surround, sill, lintel shadow, glazing bars, reflections and slatted persiane."""
    d = ImageDraw.Draw(img); rng = np.random.default_rng(seed)
    w = x1 - x0; fw = max(3, w // 12); sw = int(w * 0.16)
    if surround is not None:                                   # peperino/travertine frame around the opening
        if arch:
            r = w // 2 + sw
            d.rectangle([x0 - sw, y0 + w // 2, x1 + sw, y1], fill=surround); d.pieslice([x0 - sw, y0 - sw, x1 + sw, y0 + w + sw], 180, 360, fill=surround)
        else:
            d.rectangle([x0 - sw, y0 - sw, x1 + sw, y1], fill=surround)
            d.rectangle([x0 - sw - 4, y0 - sw - 8, x1 + sw + 4, y0 - sw + 2], fill=_shade(surround, 0.92))   # lintel / cornice
    d.rectangle([x0, y0, x1, y1], fill=_shade(glass, 0.55))                 # reveal shadow (depth)
    gx0, gy0, gx1, gy1 = x0 + fw, y0 + fw + 3, x1 - fw, y1 - fw
    if arch:
        r = w // 2
        d.pieslice([x0, y0, x1, y0 + 2 * r], 180, 360, fill=frame); d.rectangle([x0, y0 + r, x1, y1], fill=frame)
        d.pieslice([gx0, y0 + fw, gx1, y0 + 2 * r - fw], 180, 360, fill=glass); d.rectangle([gx0, y0 + r, gx1, gy1], fill=glass)
    else:
        d.rectangle([x0 + 2, y0 + 4, x1 - 2, y1], fill=frame)
        for k in range(gy1 - gy0):                                          # sky reflection gradient
            t = k / max(1, gy1 - gy0); c = tuple(int(g * (1.35 - 0.6 * t) + 30 * (1 - t)) for g in glass)
            d.line([(gx0, gy0 + k), (gx1, gy0 + k)], fill=_shade(c, 1.0))
        d.polygon([(gx0, gy0 + (gy1 - gy0) * 0.55), (gx0 + w * 0.35, gy0), (gx0 + w * 0.5, gy0), (gx0, gy0 + (gy1 - gy0) * 0.8)], fill=_shade(glass, 1.55))
        mx = (x0 + x1) // 2; d.line([(mx, gy0), (mx, gy1)], fill=frame, width=max(2, fw // 2 + 1))
        for yy in (gy0 + (gy1 - gy0) // 3, gy0 + 2 * (gy1 - gy0) // 3): d.line([(gx0, yy), (gx1, yy)], fill=frame, width=2)
    if shutters:
        sw2 = w // 2 + 2; open_ = rng.random() < 0.75
        if open_:
            for sx0 in (x0 - sw2 - (sw if surround else 2), x1 + (sw if surround else 2)):
                d.rectangle([sx0, y0, sx0 + sw2, y1], fill=shut)
                d.rectangle([sx0, y0, sx0 + sw2, y1], outline=_shade(shut, 0.6), width=2)
                for yy in range(y0 + 5, y1 - 3, 6):
                    d.line([(sx0 + 3, yy), (sx0 + sw2 - 3, yy)], fill=_shade(shut, 0.62), width=2); d.line([(sx0 + 3, yy + 2), (sx0 + sw2 - 3, yy + 2)], fill=_shade(shut, 1.18), width=1)
        else:                                                               # closed persiane
            d.rectangle([x0 + 2, y0 + 2, x1 - 2, y1], fill=shut)
            for yy in range(y0 + 6, y1 - 3, 6): d.line([(x0 + 4, yy), (x1 - 4, yy)], fill=_shade(shut, 0.62), width=2)
            d.line([((x0 + x1) // 2, y0 + 2), ((x0 + x1) // 2, y1)], fill=_shade(shut, 0.5), width=2)
    sc = surround if surround is not None else (225, 218, 205)
    d.rectangle([x0 - sw - 6, y1, x1 + sw + 6, y1 + 8], fill=sc); d.rectangle([x0 - sw - 6, y1 + 8, x1 + sw + 6, y1 + 12], fill=_shade(sc, 0.55))   # sill + shadow
    if box:                                                                  # flower box with geraniums
        d.rectangle([x0 - 4, y1 - 16, x1 + 4, y1], fill=(150, 82, 52))
        for k in range(10):
            cx = x0 + rng.integers(0, max(1, w)); cy = y1 - 18 - rng.integers(0, 10); col = [(205, 40, 50), (225, 70, 90), (70, 125, 55), (60, 110, 50)][rng.integers(4)]
            d.ellipse([cx - 6, cy - 5, cx + 6, cy + 5], fill=col)
    if rail:                                                                 # small iron balcony
        d.rectangle([x0 - sw - 14, y1 - 2, x1 + sw + 14, y1 + 10], fill=_shade(sc, 0.9))
        d.rectangle([x0 - sw - 14, y1 - 62, x1 + sw + 14, y1 - 58], fill=(40, 40, 42))
        for xx in range(x0 - sw - 12, x1 + sw + 14, 9): d.line([(xx, y1 - 60), (xx, y1)], fill=(45, 45, 48), width=2)


def draw_door(img, x0, y0, x1, y1, wood=(95, 60, 38), arch=True, frame=(200, 190, 175)):
    d = ImageDraw.Draw(img)
    r = (x1 - x0) // 2 if arch else 0; fw = 12
    d.rectangle([x0 - fw, y0 + r - fw, x1 + fw, y1], fill=frame)
    if arch:
        d.pieslice([x0 - fw, y0 - fw, x1 + fw, y0 + 2 * r + fw], 180, 360, fill=frame)
        for k in range(7):                                                   # voussoirs
            a = np.radians(180 + k * 30); cx, cy = (x0 + x1) / 2, y0 + r
            d.line([(cx + np.cos(a) * r, cy + np.sin(a) * r), (cx + np.cos(a) * (r + fw), cy + np.sin(a) * (r + fw))], fill=_shade(frame, 0.75), width=2)
        d.pieslice([x0 + 4, y0 + 4, x1 - 4, y0 + 2 * r - 4], 180, 360, fill=(60, 75, 85))   # fanlight
        for k in range(1, 4):
            a = np.radians(180 + k * 45); cx, cy = (x0 + x1) / 2, y0 + r
            d.line([(cx, cy), (cx + np.cos(a) * (r - 4), cy + np.sin(a) * (r - 4))], fill=_shade(wood, 0.7), width=2)
    else:
        d.rectangle([x0 - fw - 6, y0 - fw - 10, x1 + fw + 6, y0 - fw], fill=_shade(frame, 0.9))
    top = y0 + r
    d.rectangle([x0, top, x1, y1], fill=wood)
    mx = (x0 + x1) // 2
    for xa, xb in ((x0 + 8, mx - 6), (mx + 6, x1 - 8)):                       # two leaves with raised panels
        for ya, yb in ((top + 10, top + (y1 - top) * 0.45), (top + (y1 - top) * 0.5, y1 - 12)):
            d.rectangle([xa, ya, xb, yb], fill=_shade(wood, 1.12)); d.rectangle([xa, ya, xb, yb], outline=_shade(wood, 0.6), width=2)
    d.line([(mx, top), (mx, y1)], fill=_shade(wood, 0.45), width=3)
    d.ellipse([mx - 14, top + (y1 - top) * 0.48, mx - 6, top + (y1 - top) * 0.48 + 8], fill=(190, 160, 80))
    d.rectangle([x0 - fw - 8, y1 - 8, x1 + fw + 8, y1], fill=_shade(frame, 0.8))   # threshold step


# Atlas layout: one texture per wall style, NT tiles across x 1 down, each tile = 1 bay (3.2 m) x 1 floor (3 m).
# Tiles: 0 window (shutters), 1 door, 2 blind, 3 shop/garage door, 4 french window + balcony, 5 window + flower box
NT = 6
TW, TH = 512, 480


def wall_atlas(name, rgb, stone=False, shut=(70, 105, 70), win_style="rect", door_wood=(95, 60, 38), arch_door=True, rubble=False,
               surround=(214, 206, 190)):
    W = TW * NT
    a = plaster(W, TH, rgb, 9, stone, rubble)
    if not stone and not rubble:                                              # weathering: darker damp base + streaks
        yy = np.linspace(0, 1, TH)[:, None, None]
        a *= 1 - 0.13 * np.clip((yy - 0.82) / 0.18, 0, 1)
        streak = noise_img(W, TH, 1, 24); a *= (1 - 0.05 * np.clip(streak, 0, 3))[..., None]
    a[-22:] *= 0.86                                                           # plinth / base course
    img = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
    sur = None if (stone or rubble or win_style == "band") else surround
    wx0, wx1, wy0, wy1 = 196, 316, 118, 352
    if win_style == "arch_tall":
        for k in (0, 4, 5): draw_window(img, k * TW + 196, 60, k * TW + 316, 410, shutters=False, arch=True, glass=(60, 70, 90), surround=(200, 190, 172), seed=k)
    elif win_style == "band":
        for k in (0, 4, 5): ImageDraw.Draw(img).rectangle([k * TW + 20, 140, k * TW + 492, 280], fill=(150, 165, 175))
    else:
        draw_window(img, wx0, wy0, wx1, wy1, shutters=True, shut=shut, surround=sur, seed=1)
        draw_window(img, 4 * TW + wx0 - 4, 40, 4 * TW + wx1 + 4, wy1 + 48, shutters=True, shut=shut, surround=sur, rail=True, seed=2)
        draw_window(img, 5 * TW + wx0, wy0, 5 * TW + wx1, wy1, shutters=True, shut=shut, surround=sur, box=True, seed=3)
    draw_door(img, TW + 172, 88, TW + 340, TH - 22, wood=door_wood, arch=arch_door, frame=surround if not rubble else (150, 141, 120))
    if win_style != "band":
        d = ImageDraw.Draw(img); x0, x1 = 3 * TW + 70, 4 * TW - 70
        d.rectangle([x0 - 10, 100, x1 + 10, TH - 22], fill=_shade(surround, 0.95))
        d.rectangle([x0, 112, x1, TH - 22], fill=(96, 92, 88))
        for yy in range(120, TH - 22, 14): d.line([(x0 + 2, yy), (x1 - 2, yy)], fill=(72, 70, 68), width=3)   # rolling shutter
        d.rectangle([x0 - 16, 84, x1 + 16, 100], fill=(120, 40, 36))                                             # shop awning band
    img = img.filter(ImageFilter.SMOOTH)
    img.save(TEX / f"wall_{name}.jpg", quality=88)


def roof_tex():
    w, h = 1024, 1024   # one tile = 2 m x 2 m of coppi
    a = np.zeros((h, w, 3), np.float32)
    cols, rows = 12, 16
    cw, rh = w // cols, h // rows
    base = np.array([170, 86, 56], np.float32)
    for r in range(rows):
        for c in range(cols):
            x0, y0 = c * cw, r * rh
            shade = RNG.uniform(0.8, 1.15) * base * np.array([1, RNG.uniform(0.92, 1.08), RNG.uniform(0.9, 1.1)])
            xx = np.arange(cw)
            prof = 0.65 + 0.35 * np.sin(np.pi * (xx + 0.5) / cw)    # rounded coppo
            a[y0:y0 + rh, x0:x0 + cw] = shade * prof[None, :, None]
            a[y0 + rh - 3:y0 + rh, x0:x0 + cw] *= 0.6               # overlap shadow
    a += noise_img(w, h, 8, 1)[..., None]
    Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).save(TEX / "roof_coppi.jpg", quality=90)
    lich = noise_img(w, h, 1, 64)[..., None]; moss = np.clip(lich, 0.6, 3) - 0.6        # lichen/aged patches
    Image.fromarray(np.clip(a * np.array([0.86, 0.80, 0.74]) + moss * np.array([8, 12, 6]) - moss * 10, 0, 255).astype(np.uint8)).save(TEX / "roof_coppi_b.jpg", quality=88)
    Image.fromarray(np.clip(a * np.array([1.02, 0.86, 0.72]) + 10, 0, 255).astype(np.uint8)).save(TEX / "roof_coppi_c.jpg", quality=88)
    dk = a * np.array([0.52, 0.62, 0.66], np.float32)          # aged dark tiles (comune, castello)
    Image.fromarray(np.clip(dk, 0, 255).astype(np.uint8)).save(TEX / "roof_coppi_scuro.jpg", quality=90)
    t = plaster(256, 256, (178, 160, 138), 8)
    for i in range(0, 256, 32): t[i:i + 2] *= 0.8; t[:, i:i + 2] *= 0.8   # terrace tiles
    Image.fromarray(np.clip(t, 0, 255).astype(np.uint8)).save(TEX / "roof_terrazza.jpg", quality=90)
    s = plaster(256, 256, (150, 152, 150), 5)
    for i in range(0, 256, 16): s[:, i:i + 3] *= 0.82                         # corrugated sheet
    Image.fromarray(np.clip(s, 0, 255).astype(np.uint8)).save(TEX / "roof_lamiera.jpg", quality=90)


# House palette chosen by the user (2026-11-29) + slightly lighter/darker variants ("colori simili")
HOUSE_PALETTE = ["#a17b43", "#ab9a87", "#b58571", "#bba880", "#a89295", "#9195a0", "#b29f81", "#a2725d", "#b39f7c", "#c08b69"]
SHUTTERS = [(62, 88, 64), (92, 70, 52), (70, 92, 104), (78, 96, 82), (110, 100, 90)]


def _hex(h): h = h.lstrip("#"); return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _house_styles():
    out = {}
    for i, h in enumerate(HOUSE_PALETTE):
        base = np.array(_hex(h), float)
        out[f"casa_p{i}_0"] = dict(rgb=tuple(int(v) for v in base), shut=SHUTTERS[i % len(SHUTTERS)])
        if i in (0, 3, 6, 8):                                  # a few stone-faced variants in the warm tones
            out[f"casa_p{i}_s"] = dict(rgb=tuple(int(v) for v in base), stone=True, shut=SHUTTERS[(i + 2) % len(SHUTTERS)])
    # "colori simili": each building also gets a small per-building tint applied to its wall vertices in the viewer
    return out


STYLES = {
    "casa_tufo":   dict(rgb=(196, 170, 132), shut=(60, 92, 62)),
    "casa_ocra":   dict(rgb=(214, 178, 118), shut=(78, 104, 70)),
    "casa_rosa":   dict(rgb=(212, 160, 136), shut=(70, 90, 105)),
    "casa_crema":  dict(rgb=(226, 210, 178), shut=(95, 70, 50)),
    "casa_giallo": dict(rgb=(226, 192, 120), shut=(62, 88, 64)),
    "casa_salmone": dict(rgb=(218, 150, 112), shut=(78, 96, 82)),
    "casa_bianco": dict(rgb=(232, 226, 212), shut=(66, 84, 98)),
    "casa_grigio": dict(rgb=(188, 180, 166), shut=(92, 70, 52)),
    "pietra":      dict(rgb=(170, 152, 126), stone=True, shut=(80, 60, 40)),
    "chiesa":      dict(rgb=(186, 168, 140), stone=True, win_style="arch_tall", door_wood=(80, 50, 30)),
    "municipio":   dict(rgb=(222, 196, 150), shut=(60, 80, 60), door_wood=(70, 45, 30)),
    "chiesa_lm":   dict(rgb=(217, 199, 167), win_style="arch_tall", door_wood=(38, 60, 57)),
    "comune_lm":   dict(rgb=(217, 201, 173), shut=(112, 75, 55), door_wood=(70, 58, 48)),
    "castello_lm": dict(rgb=(130, 123, 105), rubble=True, shut=(100, 115, 111), door_wood=(53, 65, 61)),
    "industriale": dict(rgb=(196, 198, 196), win_style="band", arch_door=False),
    "annesso":     dict(rgb=(200, 188, 168), shut=(110, 100, 90), arch_door=False),
}
STYLES.update(_house_styles())


def make_textures():
    for k, v in STYLES.items():
        wall_atlas(k, **v)
    roof_tex()


# ----------------------------------------------------------------------------------------- geometry
def facade_quads(poly, z0, z1, ground_z, street_pt, party, style, levels, plain=()):
    """Wall quads with UVs into the 4-tile atlas: u in [tile/4, (tile+1)/4] per bay, v = floors."""
    V, F, UV = [], [], []
    ring = np.asarray(poly.exterior.coords)
    if not Polygon(ring).exterior.is_ccw:
        ring = ring[::-1]
    # which edge faces the street: edge whose outward normal points to the nearest street point and is closest
    best_e, best_d = -1, 1e9
    if street_pt is not None:
        for i in range(len(ring) - 1):
            p, q = ring[i], ring[i + 1]; L = np.hypot(*(q - p))
            if L < 2.5: continue
            if any(l.distance(Point((p + q) / 2)) < 0.6 for l in plain): continue
            m = (p + q) / 2; n = np.array([q[1] - p[1], -(q[0] - p[0])]) / L
            to = np.array(street_pt) - m; d = np.hypot(*to)
            if np.dot(n, to) > 0 and d < best_d: best_d, best_e = d, i
    floors = max(1, int(round((z1 - ground_z) / FLOOR)))
    fh = (z1 - ground_z) / floors
    for i in range(len(ring) - 1):
        p, q = ring[i], ring[i + 1]; L = np.hypot(*(q - p))
        if L < 0.05: continue
        mid = (p + q) / 2
        blind = L < 2.5 or party(mid) or any(l.distance(Point(mid)) < 0.6 for l in plain)
        nb = max(1, int(round(L / BAY))) if not blind else 1
        # foundation strip (below ground_z): plain plaster = blind tile
        if z0 < ground_z - 0.05:
            k = len(V); V += [(p[0], p[1], z0), (q[0], q[1], z0), (q[0], q[1], ground_z), (p[0], p[1], ground_z)]
            UV += [(2 / NT, 0), (3 / NT, 0), (3 / NT, 0.05), (2 / NT, 0.05)]; F += [(k, k + 1, k + 2), (k, k + 2, k + 3)]
        door_bay = nb // 2 if i == best_e else -1
        for f in range(floors):
            za, zb = ground_z + f * fh, ground_z + (f + 1) * fh
            for bi in range(nb):
                a = p + (q - p) * bi / nb; b = p + (q - p) * (bi + 1) / nb
                if blind: tile = 2
                elif f == 0 and bi == door_bay: tile = 1
                elif f == 0 and style not in ("chiesa", "municipio", "industriale") and i == best_e and RNG.random() < 0.15: tile = 3
                elif style == "chiesa" and f > 0: tile = 2 if (bi + f) % 2 else 0
                else: tile = 0
                if style == "chiesa" and floors > 1 and f > 0 and tile == 0 and f != floors - 1: tile = 2
                if tile == 0 and style not in ("chiesa", "municipio", "industriale", "annesso"):
                    hsh = (hash((round(float(a[0]), 1), round(float(a[1]), 1), f)) & 0xffff) / 65535
                    if f == 1 and i == best_e and hsh < 0.35: tile = 4          # balcony on the street facade, first floor
                    elif f >= 1 and hsh > 0.82: tile = 5                         # flower box
                u0, u1 = tile / NT, (tile + 1) / NT
                k = len(V); V += [(a[0], a[1], za), (b[0], b[1], za), (b[0], b[1], zb), (a[0], a[1], zb)]
                UV += [(u0, 0), (u1, 0), (u1, 1), (u0, 1)]; F += [(k, k + 1, k + 2), (k, k + 2, k + 3)]
    return np.array(V), np.array(F), np.array(UV), best_e


def tex_mesh(V, F, UV, material):
    m = trimesh.Trimesh(V, F, process=False)
    m.visual = trimesh.visual.TextureVisuals(uv=UV, material=material)
    return m


def roof_uv(m, slope_dir):
    """Planar UV for roofs: u along ridge, v along slope (2 m per texture tile)."""
    v = m.vertices
    u = v[:, :2] @ slope_dir[0] / 2.0
    w = v[:, :2] @ slope_dir[1] / 2.0 + v[:, 2] * 0.0
    return np.c_[u, w]


def box(cx, cy, z0, sx, sy, h, ang=0.0):
    m = trimesh.creation.box((sx, sy, h)); m.apply_translation((0, 0, h / 2))
    m.apply_transform(trimesh.transformations.rotation_matrix(ang, (0, 0, 1))); m.apply_translation((cx, cy, z0))
    return m


def color(m, rgb):
    m.visual = trimesh.visual.ColorVisuals(m, face_colors=np.tile(np.r_[rgb, 255], (len(m.faces), 1)).astype(np.uint8))
    return m


def battlements(poly, z, h=1.0, w=0.6, step=1.2, thick=0.5, rgb=(168, 150, 124)):
    out = []
    ring = poly.exterior
    for d in np.arange(0, ring.length, step):
        p = ring.interpolate(d); q = ring.interpolate(min(d + 0.1, ring.length))
        ang = np.arctan2(q.y - p.y, q.x - p.x)
        out.append(color(box(p.x, p.y, z, w, thick, h, ang), rgb))
    pa = M07.prism(poly.difference(poly.buffer(-thick, join_style=2)), z - 0.01, z + 0.25) if poly.area > 2 else None
    if pa is not None: out.append(color(pa, rgb))
    return out


# ----------------------------------------------------------------------------------------- photo facades (user notes)
PHOTO_CFG = ROOT / "data" / "annotations" / "overrides" / "photo_facades.json"


def sky_mask(a):
    """Sky = bright bluish/near-white region connected to the top edge of the photo."""
    from skimage import measure, morphology
    R, G, B = a[..., 0], a[..., 1], a[..., 2]; L = a.mean(-1); sat = (a.max(-1) - a.min(-1)) / (a.max(-1) + 1)
    cand = ((B > R + 8) & (B >= G - 5) & (L > 110)) | ((L > 200) & (sat < 0.12))
    lab = measure.label(cand, connectivity=1); top = set(np.unique(lab[0])) - {0}
    return morphology.opening(np.isin(lab, list(top)), morphology.disk(2))


def photo_textures(cfg):
    """Per facade: wall texture (sky replaced by the facade's mean colour) + metadata for vertical calibration."""
    out = {}
    for f in cfg:
        src = ROOT / f["photo"]
        if not src.exists(): print("  photo missing:", src); continue
        a = np.asarray(Image.open(src).convert("RGB")).astype(float)
        sky = sky_mask(a)
        h, w = sky.shape
        top_row = int(np.argmax((~sky).mean(1) > 0.25))          # first row where the building fills a quarter of the width
        fill = a[~sky].mean(0)
        img = a.copy(); img[sky] = fill
        im = Image.fromarray(img.astype(np.uint8)).filter(ImageFilter.SMOOTH)
        name = f"photo_{f['name']}.jpg"; im.save(TEX / name, quality=90)
        out[f["name"]] = dict(file=name, top_frac=top_row / h, aspect=h / w)
    return out


def photo_facade_meshes(f, meta, units, others, oz, ox, oy, mat):
    """Project the photo orthographically on the group's outer walls facing facing_az (outline of the union)."""
    from shapely.ops import unary_union
    az = np.radians(f["facing_az"]); d = np.array([np.sin(az), np.cos(az)])
    U = unary_union([g.buffer(0.25, join_style=2) for g in units.geometry]).buffer(-0.25, join_style=2)
    U = max(getattr(U, "geoms", [U]), key=lambda g: g.area)
    ring = np.asarray(U.simplify(0.3).exterior.coords)
    if not Polygon(ring).exterior.is_ccw: ring = ring[::-1]
    O = unary_union([g for g in others if g.distance(U) < 30]) if len(others) else None
    t = np.array([d[1], -d[0]])                                   # facade axis, left -> right for a viewer facing the wall
    edges = []
    for i in range(len(ring) - 1):
        p, q = ring[i], ring[i + 1]; L = np.hypot(*(q - p))
        if L < 1.0: continue
        n = np.array([q[1] - p[1], -(q[0] - p[0])]) / L
        if n @ d < 0.45: continue
        m = (p + q) / 2
        if "toward" in f:      # only walls that actually look onto the square
            P = np.array(f["toward"]); to = P - m
            if n @ to / np.hypot(*to) < 0.3: continue
            if O is not None and LineString([m + n * 0.5, P]).intersects(O): continue
        if O is not None and O.distance(Point(m + n * 0.4)) < 0.3: continue      # party wall with a non-group building
        inner = Point(m - n * 0.4)
        u_ = units[units.contains(inner)]
        if not len(u_): u_ = units.iloc[[int(np.argmin(units.distance(inner)))]]
        r = u_.iloc[0]
        top = r.eaves_elevation_m + (r.roof_height_m or 0) * 0.0
        edges.append((p, q, n, r.ground_elevation_m, top))
    if not edges: return []
    proj = np.concatenate([[p @ t, q @ t] for p, q, *_ in edges])
    umin, umax = proj.min(), proj.max(); W = umax - umin
    g0 = min(e[3] for e in edges) - 0.5
    zmax = max(units.eaves_elevation_m + units.roof_height_m.fillna(0))
    H = (zmax - g0) / max(1 - meta["top_frac"], 0.3)             # photo top row = this height above g0
    parts = []
    for p, q, n, gz, top in edges:
        a, b = p + n * 0.06, q + n * 0.06
        za, zb = min(gz, g0 + 0.5) - 0.6, top
        V = np.array([(a[0], a[1], za), (b[0], b[1], za), (b[0], b[1], zb), (a[0], a[1], zb)])
        uv = np.c_[(V[:, :2] @ t - umin) / W, np.clip((V[:, 2] - g0) / H, 0, 1)]
        V[:, 0] -= ox; V[:, 1] -= oy; V[:, 2] -= oz
        m = trimesh.Trimesh(V, [(0, 1, 2), (0, 2, 3)], process=False)
        m.visual = trimesh.visual.TextureVisuals(uv=uv, material=mat); parts.append(m)
    print(f"  photo facade {f['name']}: {len(edges)} walls, width {W:.1f} m, photo height {H:.1f} m (facade top {zmax - g0:.1f} m)")
    return parts


def main():
    make_textures()
    O = json.loads((OUTPUTS / "origin.json").read_text())
    ox, oy, oz = O["origin_x"], O["origin_y"], O["origin_z"]
    b = gpd.read_file(PROCESSED / "castiglione_buildings.gpkg", layer="buildings")
    b = b[~b.underground.fillna(False).astype(bool) & b.ground_elevation_m.notna() & b.eaves_elevation_m.notna()].copy()
    osm = gpd.read_file(INTER / "base.gpkg", layer="osm_buildings")
    church_osm = osm[osm.name.fillna("").str.contains("Chiesa")].geometry
    cols = pd.read_csv(PROCESSED / "building_colors.csv").set_index("building_id")
    st = gpd.read_file(PROCESSED / "castiglione_streets.gpkg", layer="streets")
    S = shapely.STRtree(list(st.geometry))
    allg = list(b.geometry.values); T = shapely.STRtree(allg)

    def archetype(r):
        uso = str(r.uso or ""); tip = str(r.tipologia or "")
        if uso.startswith("05") and tip == "torre": return "torre"
        if uso.startswith("05") or any(r.geometry.intersection(g).area > 0.3 * r.geometry.area for g in church_osm): return "chiesa"
        if uso.startswith("0201"): return "municipio"
        if tip == "torre": return "torre"
        if tip.startswith("rudere"): return "rudere"
        if uso.startswith("0801") or tip in ("capannone",): return "industriale"
        if r.source == "DBGT2020_EDI_MIN" or tip.startswith("edificio minore") or "tettoia" in tip or "baracca" in tip or tip in ("silos",) or r.footprint_area_m2 < 18: return "annesso"
        return "casa"

    b["arch"] = [archetype(r) for r in b.itertuples()]
    LM = landmarks.build_all(b, (ox, oy, oz), None)
    lm_ids = set(LM.parts) | set(LM.style) | LM.skip
    lm_parents = set(b[b.building_id.isin(lm_ids)].parent_building_id)
    # church: tallest unit of the church parent gets the bell tower (not for hand-modelled landmarks)
    ch = b[(b.arch == "chiesa") & ~b.parent_building_id.isin(lm_parents)]
    bell_id = ch.sort_values("height_m").building_id.iloc[-1] if len(ch) else None

    mats = {}
    def mat(name, file):
        if name not in mats:
            mats[name] = trimesh.visual.material.SimpleMaterial(image=Image.open(TEX / file), diffuse=(255, 255, 255, 255))
            mats[name].name = name.replace("wall_", "")          # e.g. "casa_p3_0": the viewer tints house walls per building
        return mats[name]

    PH = json.loads(PHOTO_CFG.read_text())["facades"] if PHOTO_CFG.exists() else []
    PHM = photo_textures(PH)
    photo_parts = {}
    for f in PH:
        if f["name"] not in PHM: continue
        if f.get("mode", "model") == "model" and set(f["buildings"]) & lm_ids: continue   # 3D model replaces the photo
        units = b[b.building_id.isin(f["buildings"])]
        if not len(units): continue
        others = [g for g, i in zip(b.geometry, b.building_id) if i not in set(f["buildings"])]
        pm = mat("photo_" + f["name"], PHM[f["name"]]["file"])
        photo_parts[units.building_id.iloc[0]] = photo_facade_meshes(f, PHM[f["name"]], units, others, oz, ox, oy, pm)

    CASA = [k for k in STYLES if k.startswith("casa_p") and not k.endswith("_s")]
    CASA_STONE = [k for k in STYLES if k.startswith("casa_p") and k.endswith("_s")]
    scene = trimesh.Scene(); n = 0; counts = {}
    for r in b.itertuples():
        geom = r.geometry
        a = r.arch; counts[a] = counts.get(a, 0) + 1
        if a == "casa":
            # colour family from the observed roof hue for variety + a few stone houses in the historic core
            h = abs(hash(r.parent_building_id)) % 100
            hh = abs(hash((r.parent_building_id, "col"))) % 1000
            style = CASA[hh % len(CASA)] if h > 12 else CASA_STONE[hh % len(CASA_STONE)]
        else:
            style = {"chiesa": "chiesa", "municipio": "municipio", "torre": "pietra", "rudere": "pietra", "industriale": "industriale", "annesso": "annesso"}[a]
        style = LM.style.get(r.building_id, style)
        if r.building_id in LM.skip:
            parts = list(LM.parts.get(r.building_id, []))
            for k, m in enumerate(parts):
                m.apply_transform(np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], float))
                scene.add_geometry(m, node_name=f"{r.building_id}__{k}", geom_name=f"{r.building_id}__{k}")
            n += 1; continue
        wmat = mat("wall_" + style, f"wall_{style}.jpg")
        z_eav = LM.eaves.get(r.building_id, r.eaves_elevation_m - oz)
        gz = r.ground_elevation_m - oz
        base = r.unit_base_elevation_m - oz
        ring0 = np.asarray((geom.geoms[0] if isinstance(geom, MultiPolygon) else geom).exterior.coords)[:, :2]
        tz = TS.sample(OUTPUTS, ring0[:, 0], ring0[:, 1])
        z0 = min(base, float(np.nanmin(tz)) - 0.3 - oz) if np.isfinite(tz).any() and (r.dbgt_portion in (None, "al suolo") or pd.isna(r.dbgt_portion)) else base
        if z_eav - z0 < 0.3: z_eav = z0 + 0.3
        c = geom.representative_point()
        sp = st.geometry.iloc[S.nearest(c)].interpolate(st.geometry.iloc[S.nearest(c)].project(c))
        parts = []
        neigh = [allg[k] for k in T.query(geom.buffer(0.6)) if allg[k] is not geom and not allg[k].equals(geom)]
        party = (lambda m, nb=neigh: any(g.distance(Point(m)) < 0.4 for g in nb))
        pitched = a not in ("rudere", "torre", "industriale") and r.roof_shape not in ("flat", "flat_lidar", "flat_canopy") and (r.roof_height_m or 0) > 0.05
        if a == "chiesa": pitched = True
        rh = r.roof_height_m if r.roof_height_m and r.roof_height_m > 0.05 else 2.0
        if a == "chiesa": rh = max(rh, 3.0)
        for p in (geom.geoms if isinstance(geom, MultiPolygon) else [geom]):
            p = Polygon(np.asarray(p.exterior.coords)[:, :2] - [ox, oy])
            if not p.is_valid or p.area < 0.5: p = p.buffer(0)
            for q in (p.geoms if isinstance(p, MultiPolygon) else [p]):
                if q.area < 0.5: continue
                spl = (sp.x - ox, sp.y - oy)
                V, F, UV, door_edge = facade_quads(q, z0, z_eav, max(gz, z0), spl,
                                                   lambda m, f=party: f((m[0] + ox, m[1] + oy)), style, None,
                                                   LM.plain.get(r.building_id, ()))
                if len(F):
                    wm = tex_mesh(V, F, UV, wmat)
                    if style.startswith("casa_p"): wm.metadata["wcasa"] = True
                    parts.append(wm)
                if a in ("casa", "municipio") and r.building_id not in LM.parts and q.area > 12:
                    trim = tuple(int(min(255, v * 1.12)) for v in STYLES[style]["rgb"])
                    band = q.buffer(0.14, join_style=2).difference(q)
                    for bp in getattr(band, "geoms", [band]):
                        if bp.geom_type == "Polygon" and bp.area > 0.02:
                            parts.append(color(M07.prism(bp, z_eav - 0.32, z_eav), trim))                       # eaves cornice
                            if z_eav - max(gz, z0) > 4.5: parts.append(color(M07.prism(bp, max(gz, z0) + FLOOR - 0.12, max(gz, z0) + FLOOR), trim))   # string course
                    pl = q.buffer(0.08, join_style=2).difference(q)
                    for bp in getattr(pl, "geoms", [pl]):
                        if bp.geom_type == "Polygon" and bp.area > 0.02: parts.append(color(M07.prism(bp, z0, max(gz, z0) + 0.45), tuple(int(v * 0.72) for v in STYLES[style]["rgb"])))
                # roof
                if r.building_id in LM.skip_roof:
                    pass
                elif pitched:
                    rf = M07.roof(q, z_eav, rh)
                    if rf is not None:
                        rect = np.asarray(q.minimum_rotated_rectangle.exterior.coords)[:4]
                        e1 = rect[1] - rect[0]; e2 = rect[2] - rect[1]
                        if np.hypot(*e1) < np.hypot(*e2): e1, e2 = e2, e1
                        u = e1 / np.hypot(*e1); nrm = np.array([-u[1], u[0]])
                        UVr = np.c_[rf.vertices[:, :2] @ u / 2.0, (np.abs((rf.vertices[:, :2] - rect.mean(0)) @ nrm)) / 2.0 * 1.15]
                        rmn = LM.roof_style.get(r.building_id, ["roof_coppi", "roof_coppi_b", "roof_coppi_c"][abs(hash(r.parent_building_id)) % 3])
                        rf.visual = trimesh.visual.TextureVisuals(uv=UVr, material=mat(rmn, rmn + ".jpg"))
                        parts.append(rf)
                        # ridge cap + chimneys (houses only)
                        if a in ("casa", "municipio") and r.building_id not in LM.parts:
                            ctr = rect.mean(0); L1 = np.hypot(*e1) / 2 + 0.3
                            ridge = box(ctr[0], ctr[1], z_eav + rh - 0.06, 2 * L1, 0.32, 0.16, np.arctan2(u[1], u[0]))
                            parts.append(color(ridge, (150, 78, 54)))
                            nch = 0 if q.area < 30 else (1 if q.area < 120 else 2)
                            for kc in range(nch):
                                hsh = (abs(hash((r.building_id, kc))) % 1000) / 1000
                                t_ = (hsh - 0.5) * 1.4 * L1; side = 1 if kc % 2 else -1
                                half_ = np.hypot(*e2) / 2; off = side * half_ * 0.35
                                cxy = ctr + u * t_ + nrm * off
                                if not q.buffer(-0.6).contains(Point(cxy)): continue
                                zr = z_eav + rh - rh * abs(off) / max(half_, 0.1)
                                parts.append(color(box(cxy[0], cxy[1], zr - 0.4, 0.6, 0.6, 1.5, np.arctan2(u[1], u[0])), STYLES[style]["rgb"]))
                                parts.append(color(box(cxy[0], cxy[1], zr + 1.1, 0.8, 0.8, 0.12, np.arctan2(u[1], u[0])), (170, 160, 145)))
                                parts.append(color(box(cxy[0], cxy[1], zr + 1.22, 0.5, 0.5, 0.25, np.arctan2(u[1], u[0])), (150, 82, 56)))
                        gw = M07.gable_walls(q, z_eav, rh)
                        if gw is not None:
                            gu = np.c_[np.full(len(gw.vertices), 2.5 / NT), np.clip((gw.vertices[:, 2] - z_eav) / FLOOR, 0, 1)]
                            gw.visual = trimesh.visual.TextureVisuals(uv=gu, material=wmat); parts.append(gw)
                else:
                    v2, t = M07.tri_polygon(q)
                    top = trimesh.Trimesh(np.c_[v2, np.full(len(v2), z_eav)], t, process=False)
                    rmat = "roof_lamiera" if a == "industriale" else "roof_terrazza"
                    top.visual = trimesh.visual.TextureVisuals(uv=v2 / 4.0, material=mat(rmat, rmat + ".jpg")); parts.append(top)
                    if a in ("torre", "rudere"):
                        parts += battlements(q, z_eav, 1.0 if a == "torre" else 0.8)
                        if a == "torre":   # machicolation corbels ring
                            ring = q.buffer(0.35, join_style=2).difference(q)
                            if not ring.is_empty: parts.append(color(M07.prism(ring if ring.geom_type == "Polygon" else max(ring.geoms, key=lambda g: g.area), z_eav - 0.9, z_eav), (160, 142, 118)))
                    elif q.area > 20 and a != "industriale":
                        ring = q.difference(q.buffer(-0.25, join_style=2))
                        for rp in getattr(ring, "geoms", [ring]):
                            if rp.geom_type == "Polygon" and rp.area > 0.05: parts.append(color(M07.prism(rp, z_eav, z_eav + 0.8), STYLES[style]["rgb"]))
                # landmark extras
                if a == "chiesa" and r.building_id == bell_id:
                    rect = np.asarray(q.minimum_rotated_rectangle.exterior.coords)[:4]; e1 = rect[1] - rect[0]
                    ang = np.arctan2(e1[1], e1[0]); corner = rect[0] + (rect.mean(0) - rect[0]) * 0.25
                    th = z_eav + rh + 9.0
                    parts.append(color(box(corner[0], corner[1], z0, 4.2, 4.2, th - z0, ang), (180, 160, 132)))
                    parts.append(color(box(corner[0], corner[1], th, 4.8, 4.8, 0.4, ang), (160, 142, 118)))
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):   # belfry openings (dark arches)
                        cx_ = corner[0] + (np.cos(ang) * dx - np.sin(ang) * dy) * 2.12; cy_ = corner[1] + (np.sin(ang) * dx + np.cos(ang) * dy) * 2.12
                        parts.append(color(box(cx_, cy_, th - 3.2, 1.2 if dy == 0 else 0.1, 0.1 if dy == 0 else 1.2, 2.4, ang), (40, 35, 32)))
                    cone = trimesh.creation.cone(3.2, 4.0, sections=4); cone.apply_transform(trimesh.transformations.rotation_matrix(ang + np.pi / 4, (0, 0, 1)))
                    cone.apply_translation((corner[0], corner[1], th + 0.4)); parts.append(color(cone, (150, 80, 56)))
                    cr = box(corner[0], corner[1], th + 4.3, 0.15, 0.15, 1.6, ang); parts.append(color(cr, (60, 60, 60)))
                    parts.append(color(box(corner[0], corner[1], th + 5.2, 0.9, 0.15, 0.15, ang), (60, 60, 60)))
                if a == "municipio" and door_edge >= 0 and r.parent_building_id not in lm_parents:
                    rg = np.asarray(q.exterior.coords)
                    if not Polygon(rg).exterior.is_ccw: rg = rg[::-1]
                    p_, q_ = rg[door_edge], rg[door_edge + 1]; m_ = (p_ + q_) / 2; L_ = np.hypot(*(q_ - p_)); ang = np.arctan2(*(q_ - p_)[::-1])
                    nrm = np.array([q_[1] - p_[1], -(q_[0] - p_[0])]) / L_
                    bal = m_ + nrm * 0.6
                    parts.append(color(box(bal[0], bal[1], max(gz, z0) + FLOOR, min(L_ * 0.4, 4), 1.2, 0.15, ang), (200, 190, 175)))
                    parts.append(color(box(bal[0] + nrm[0] * 0.55, bal[1] + nrm[1] * 0.55, max(gz, z0) + FLOOR + 0.15, min(L_ * 0.4, 4), 0.06, 1.0, ang), (40, 40, 40)))
                    pole = m_ + nrm * 0.3
                    parts.append(color(box(pole[0], pole[1], z_eav - 1.5, 0.08, 0.08, 3.0, ang), (60, 60, 60)))
                    for k_, cc in enumerate([(0, 140, 70), (245, 245, 245), (205, 33, 42)]):
                        fl = m_ + nrm * 0.3 + np.array([np.cos(ang), np.sin(ang)]) * (0.35 + 0.5 * k_)
                        parts.append(color(box(fl[0], fl[1], z_eav + 0.6, 0.5, 0.03, 0.9, ang), cc))
                    clk = m_ + nrm * 0.05
                    cyl = trimesh.creation.cylinder(0.55, 0.1, sections=20); cyl.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, (np.cos(ang), np.sin(ang), 0)))
                    cyl.apply_translation((clk[0], clk[1], z_eav - 0.9)); parts.append(color(cyl, (245, 240, 225)))
        parts += photo_parts.get(r.building_id, [])
        parts += LM.parts.get(r.building_id, [])
        for key, (poly, ze, rh_, rm) in LM.extra_roofs.items():
            if key.split("_rb")[0] == r.building_id:
                for qq in getattr(poly, "geoms", [poly]):
                    rf = M07.roof(qq, ze, rh_)
                    if rf is None: continue
                    rect = np.asarray(qq.minimum_rotated_rectangle.exterior.coords)[:4]
                    e1 = rect[1] - rect[0]; e2 = rect[2] - rect[1]
                    if np.hypot(*e1) < np.hypot(*e2): e1, e2 = e2, e1
                    u = e1 / np.hypot(*e1); nrm = np.array([-u[1], u[0]])
                    rf.visual = trimesh.visual.TextureVisuals(uv=np.c_[rf.vertices[:, :2] @ u / 2.0, np.abs((rf.vertices[:, :2] - rect.mean(0)) @ nrm) / 2.0 * 1.15], material=mat(rm, rm + ".jpg"))
                    parts.append(rf)
                    gw = M07.gable_walls(qq, ze, rh_)
                    if gw is not None:
                        gw.visual = trimesh.visual.TextureVisuals(uv=np.c_[np.full(len(gw.vertices), 2.5 / NT), np.clip((gw.vertices[:, 2] - ze) / FLOOR, 0, 1)], material=wmat); parts.append(gw)
        if not parts: continue
        # keep textured and coloured parts as separate geometries under one node name prefix
        for k, m in enumerate(parts):
            m.apply_transform(np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], float))
            tag = "w" if m.metadata.get("wcasa") else ""
            scene.add_geometry(m, node_name=f"{r.building_id}__{tag}{k}", geom_name=f"{r.building_id}__{tag}{k}")
        n += 1
    out = OUTPUTS / "castiglione_buildings_styled.glb"
    scene.export(out, include_normals=True)
    print("styled buildings", n, counts, "size MB", round(out.stat().st_size / 1e6, 1))


if __name__ == "__main__":
    main()
