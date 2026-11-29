"""Shared ground-elevation sampler on the map terrain heightfield chunks (outputs/map/terrain/*.f32).

Returns orthometric elevations (m a.s.l.); NaN where no chunk exists (e.g. before 09_map.py has run).
"""
import json
from pathlib import Path
import numpy as np

_cache = {}


def load(outputs: Path):
    key = str(outputs)
    if key in _cache:
        return _cache[key]
    mf = outputs / "map" / "manifest.json"
    if not mf.exists():
        _cache[key] = None
        return None
    M = json.loads(mf.read_text())
    grids = {}
    for c in M["chunks"]:
        H = np.fromfile(outputs / "map" / "terrain" / f"{c['id']}.f32", dtype="<f4").reshape(c["n"], c["n"]) + M["origin"]["z"]
        grids[(c["cx"], c["cy"])] = (c, H)
    _cache[key] = (M["chunk_size"], grids)
    return _cache[key]


def sample(outputs: Path, E, N):
    g = load(outputs)
    E = np.atleast_1d(np.asarray(E, float)); N = np.atleast_1d(np.asarray(N, float))
    out = np.full(len(E), np.nan)
    if g is None:
        return out
    CH, grids = g
    kx = np.floor(E / CH).astype(int); ky = np.floor(N / CH).astype(int)
    for key in set(zip(kx.tolist(), ky.tolist())):
        if key not in grids:
            continue
        m = (kx == key[0]) & (ky == key[1])
        c, H = grids[key]; n, s = c["n"], c["step"]
        fx = (E[m] - c["e0"]) / s; fy = (c["n0"] + CH - N[m]) / s
        j = np.clip(np.floor(fx).astype(int), 0, n - 2); i = np.clip(np.floor(fy).astype(int), 0, n - 2)
        tx = np.clip(fx - j, 0, 1); ty = np.clip(fy - i, 0, 1)
        out[m] = (H[i, j] * (1 - tx) * (1 - ty) + H[i, j + 1] * tx * (1 - ty) + H[i + 1, j] * (1 - tx) * ty + H[i + 1, j + 1] * tx * ty)
    return out
