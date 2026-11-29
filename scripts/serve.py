"""Local server for the viewer: static files without caching + annotation API (localhost only).

Usage: python3 scripts/serve.py [port] [--lan]   -> http://127.0.0.1:8765/outputs/viewer.html
  --lan  also listen on the local network (open http://<this-mac-ip>:8765/outputs/viewer.html on the phone);
         other devices can view the map; notes are edited only from this computer.

API
  GET  /api/annotations      -> {"annotations": [...]}           (data/annotations/annotations.json)
  POST /api/annotations      body {"annotations": [...], "groups": [{id, name, buildings}]} -> saves JSON (atomic) + GeoJSON copy for GIS tools
  GET  /api/photos           -> {"photos": ["chiesa/IMG_01.jpg", ...]}  (files under data/raw/foto/)
Annotation coordinates are stored in EPSG:25833 (E, N) so they are independent of the viewer.
"""
import sys, json, os, http.server, functools, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANN_DIR = ROOT / "data" / "annotations"
ANN = ANN_DIR / "annotations.json"
FOTO = ROOT / "data" / "raw" / "foto"
IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".tif", ".tiff"}


def to_geojson(items):
    feats = []
    for a in items:
        t = a.get("targets", {})
        props = {k: v for k, v in a.items() if k != "targets"}
        props["buildings"] = t.get("buildings", [])
        geom = None
        if t.get("zone"):
            ring = t["zone"] + [t["zone"][0]]
            geom = {"type": "Polygon", "coordinates": [ring]}
        elif t.get("point"):
            geom = {"type": "Point", "coordinates": t["point"]}
        feats.append({"type": "Feature", "properties": props, "geometry": geom})
    return {"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "EPSG:25833"}}, "features": feats}


def allowed_writer(ip):
    """Localhost always; with --lan also private home-network addresses (phone/tablet on the same Wi-Fi)."""
    import ipaddress
    try: a = ipaddress.ip_address(ip.split("%")[0].removeprefix("::ffff:"))
    except ValueError: return False
    return a.is_loopback or (LAN and a.is_private)


LAN = "--lan" in sys.argv


class Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store, max-age=0")
        super().end_headers()

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        if self.path.startswith("/api/annotations"):
            data = json.loads(ANN.read_text()) if ANN.exists() else {"annotations": []}
            data.setdefault("groups", [])
            return self._json(data)
        if self.path.startswith("/api/photos"):
            FOTO.mkdir(parents=True, exist_ok=True)
            ph = sorted(str(p.relative_to(FOTO)) for p in FOTO.rglob("*") if p.is_file() and p.suffix.lower() in IMG_EXT)
            return self._json({"photos": ph, "folder": str(FOTO)})
        return super().do_GET()

    def do_POST(self):
        if not self.path.startswith("/api/annotations"):
            return self._json({"error": "not found"}, 404)
        if not allowed_writer(self.client_address[0]):
            return self._json({"error": "forbidden: notes can be saved only from this computer or the home network"}, 403)
        n = int(self.headers.get("Content-Length", "0"))
        if n > 5_000_000:
            return self._json({"error": "too large"}, 413)
        try:
            data = json.loads(self.rfile.read(n))
            items = data["annotations"]
            groups = data.get("groups", [])
            assert isinstance(items, list) and isinstance(groups, list)
        except Exception as e:
            return self._json({"error": f"bad request: {e}"}, 400)
        ANN_DIR.mkdir(parents=True, exist_ok=True)
        out = {"updated": datetime.datetime.now().isoformat(timespec="seconds"), "crs": "EPSG:25833", "annotations": items, "groups": groups}
        tmp = ANN.with_suffix(".tmp"); tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1)); os.replace(tmp, ANN)
        (ANN_DIR / "annotations.geojson").write_text(json.dumps(to_geojson(items), ensure_ascii=False, indent=1))
        return self._json({"ok": True, "count": len(items)})


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    port = int(args[0]) if args else 8765
    host = "0.0.0.0" if "--lan" in sys.argv else "127.0.0.1"
    for sub in ("chiesa", "comune", "castello", "piazza", "altro"):
        (FOTO / sub).mkdir(parents=True, exist_ok=True)
    http.server.ThreadingHTTPServer((host, port), functools.partial(Handler, directory=str(ROOT))).serve_forever()
