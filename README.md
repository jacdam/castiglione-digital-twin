# Castiglione in Teverina — 3D Digital Twin

A reproducible pipeline that builds a 3D model of the municipality of **Castiglione in Teverina** (VT, Lazio;
ISTAT 056018, Belfiore C315). Every building is a separate object with its height, its ground and roof
elevations, and a record of where each value came from.

## Quick start (no pipeline needed)

The generated map (`outputs/` and `data/processed/castiglione_buildings.geojson`) is committed, so after cloning:

```bash
python3 scripts/serve.py      # then open http://127.0.0.1:8765/outputs/viewer.html
```

The raw data (~5 GB, `data/raw/`) is only needed to regenerate the map with the pipeline below.

## Run the pipeline

```bash
uv venv .venv && uv pip install --python .venv/bin/python geopandas rasterio shapely pyproj pyogrio requests \
    numpy pandas trimesh scipy mapbox_earcut networkx pillow tabulate
.venv/bin/python scripts/01_download.py        # idempotent downloads -> data/raw (never modified)
.venv/bin/python scripts/02_prepare_layers.py  # extract + normalise -> data/intermediate/base.gpkg
.venv/bin/python scripts/03_inspect_dbgt.py    # attribute / Z inspection printout
.venv/bin/python scripts/04_unify_footprints.py
.venv/bin/python scripts/05_sample_lidar.py    # resumable (SQLite cache), ~1–2 h on the public service
.venv/bin/python scripts/06_heights.py         # -> data/processed/castiglione_buildings.{gpkg,geojson,csv}
.venv/bin/python scripts/07_mesh.py            # -> outputs/castiglione_buildings.{glb,obj}
.venv/bin/python scripts/08_report.py          # -> reports/quality_report.md, missing_data.csv
.venv/bin/python scripts/09_map.py             # -> outputs/map/ terrain, land-cover textures, trees, walls, places
.venv/bin/python scripts/10_streets.py         # -> street names (DBGT network + ANNCSU + OSM), labels, search index
.venv/bin/python scripts/11_ortho.py           # AGEA 2023 ortho, 25 cm (urban) / 1 m — remote COG range reads (~200 MB)
.venv/bin/python scripts/12_colors.py          # roof colours from ortho + photo-blended terrain textures
.venv/bin/python scripts/07_mesh.py            # re-run: gabled roofs, photo roof colours, foundations on terrain
.venv/bin/python scripts/11_ortho.py --native  # 20 cm tiles on roads, for road-paint detection (~300 MB)
.venv/bin/python scripts/14_detect.py          # photo analysis: cars, extra vegetation, road markings, zebra crossings
.venv/bin/python scripts/16_vegetation.py      # photo canopy -> 3D trees, shrubs, hedges
.venv/bin/python scripts/13_props.py           # detected + random parked cars, flower beds, hedges, pools, kerbs, lamps, benches
.venv/bin/python scripts/15_clean_textures.py  # photo-free ground: asphalt, paving, gravel, grass + edge lines, crossings, stalls
.venv/bin/python scripts/17_collision.py       # walk-mode collision: building footprints + walls
.venv/bin/python scripts/18_architecture.py    # styled buildings: doors/windows facing the street, coppi roofs, church, town hall, towers
python3 scripts/serve.py                       # no-cache local server -> http://127.0.0.1:8765/outputs/viewer.html
python3 scripts/serve.py      # then open http://127.0.0.1:8765/outputs/viewer.html
```

## Deliverables

| File | Content |
|---|---|
| `data/processed/castiglione_buildings.gpkg` / `.geojson` / `.csv` | Building data model (EPSG:25833; GeoJSON in WGS84) |
| `outputs/castiglione_buildings.glb` / `.obj` | One mesh node per building (`building_id`), walls + roof |
| `outputs/map/` | Terrain heightfield chunks (2.5–10 m), DBGT land-cover textures, 125k trees, walls/fences/hedges/bridges/poles, places, street labels, minimap |
| `data/processed/castiglione_streets.gpkg` | Road centreline strokes with official names (ANNCSU/OSM) + ANNCSU house numbers |
| `outputs/origin.json` | Local mesh origin (subtract it from EPSG:25833 coordinates and orthometric Z) |
| `outputs/map/props.glb`, `props_instances.json` | Urban dressing placed on DBGT geometries |
| `data/processed/building_colors.csv` | Roof colour per building (ortho) + stylised wall colour |
| `outputs/viewer.html` | 3D map: pan/fly anywhere, search streets/places, minimap, layers, legend, building info |
| `reports/quality_report.md`, `reports/missing_data.csv` | QC report |
| `docs/sources.md` | Sources, endpoints, licences, findings and limitations |

## First-person walk mode
In the viewer: **🚶 Cammina in prima persona**, the 🚶 button next to each street/place in the search (starts on that street, facing along it), or Alt + double click on a point. WASD to move, mouse to look around (click to capture the mouse), Shift to run,
Space to jump, C to crouch, V for free flight, Esc to go back to the map. Collisions with buildings and walls come from `scripts/17_collision.py`; gravity follows the 1 m LiDAR-validated terrain; steps taller than 1.2 m (tuff spurs) block you.

## Map notes (instructions for later)
"Note e istruzioni" panel in the viewer: select buildings, zones or points and write the instruction. The notes are saved to `data/annotations/annotations.json` (requires `python3 scripts/serve.py`). Photos go in `data/raw/foto/`. See `docs/annotations.md`.

## Landmarks of Piazza Maggiore (church, town hall, castle)
`scripts/landmarks.py`, called by `18_architecture.py`, builds 3D models of the church (facade with pilasters, pediment, volutes, portal and a bell tower with clock, belfry, bell and octagonal drum), the town hall (five arches, two rows of five windows with brick surrounds, brick string courses, coat of arms, flags) and the castle (Guelph-battlemented tower with a battered base, two rows of five windows, three entrances, a taller wing).
- Shapes and colours come from the user's descriptions of their photos (ChatGPT JSON, `data/annotations/overrides/landmarks/`, `docs/landmark_schema.md`).
- Position, footprint and heights come from DBGT.
- The facades are the ones looking onto Piazza Maggiore.
- The projected photos (`photo_facades.json`) are only used when a building has no model (`"mode": "photo"`).
These are interpretations, not surveys.

## Hand-described zones
`scripts/19_zones.py` (run after 18) builds the zones the user described in notes. Each zone is configured in `data/annotations/overrides/zones/*.json`. The script writes `outputs/map/zones.glb`, `zones_collision.json` and `zones_mask.json`. The viewer hides the generic trees and props inside each zone polygon.
Zones built so far:
- **Alberetti**: the war memorial garden on Piazza Maggiore. It is a flat platform at piazza level (`"flat": {"level": "auto"}`): its vertical sides drop to the green area, a parapet and railing run along every edge that drops more than 1.5 m, and the viewer flattens the terrain and walking height inside it.

## Mobile game mode
On touch devices, or with `viewer.html?game`, the viewer opens full screen in landscape.
- **Start screen**: "Gioca da Piazza Maggiore" or "Esplora la mappa".
- **Twin-stick controls**: a floating joystick on the left half of the screen moves you (analogue; pushing it to the edge makes you run). Dragging on the right half turns the view. Buttons: jump, run, crouch, fly (with up/down), 🗺 back to the map.
- **Map**: ☰ opens the menu with search, layers, legend and notes; "Gioca qui" starts walking from the map.
- A rotation screen asks you to turn the phone when it is held upright. Rendering quality adapts to keep the frame rate up.
To open it from a phone on the same Wi-Fi: `python3 scripts/serve.py 8765 --lan`, then visit `http://<mac-ip>:8765/outputs/viewer.html`. Saving notes stays restricted to the Mac.

## Shops
`scripts/20_shops.py` reads `data/annotations/overrides/shops/shops.json` and builds a stylised ground-floor shop front for each shop on the wall facing its street: glazing, a sign with the name, awning, lamps, tables, parasols and planters. It writes `outputs/map/shops.glb`, `shops.json` (used for search and labels) and `shops_collision.json`.
- Addresses come from public listings: Sky Trova Bar, the Sisal store locator and Facebook pages.
- Positions come from the ANNCSU house number when it has real coordinates; otherwise the building is chosen from the street.
- Google Maps is not used (terms of service).
Shops so far: Bar del Corso (Corso Roma 21) and Bar Lillo (Via del Masseto 1).

## Deploy su Netlify

`scripts/build_site.sh` crea in `dist/` un sito statico: viewer, `outputs/map/` e il GeoJSON degli edifici. Le note vengono copiate in sola lettura come `api/annotations.json`. I dati del viewer sono in git, quindi il deploy si può fare da qualsiasi clone:

    netlify deploy --build          # anteprima
    netlify deploy --build --prod   # produzione

Sul sito pubblicato la mappa funziona tutta, ma le note non si possono salvare: per modificarle serve `scripts/serve.py` in locale. Dopo ogni modifica alle note, rifai il deploy.

## House colours
House walls use the palette chosen by the user (`HOUSE_PALETTE` in `scripts/18_architecture.py`): #a17b43 #ab9a87 #b58571 #bba880 #a89295 #9195a0 #b29f81 #a2725d #b39f7c #c08b69. Each colour has one plaster texture, and four warm tones also have a stone-faced variant. To get "similar colours" without more textures, the viewer gives each house a small brightness and warm/cool tint (±7 %).

## Sky and lighting
The sky is a golden-hour sky generated by a shader in `viewer.html`: a gradient from blue to warm horizon, a low sun in the WSW with its glow, and moving fbm clouds lit gold on the sun side. Warm sun and hemisphere lights match it. It uses no external images.

## Tree cleanup
`scripts/21_tree_cleanup.py` (run after 16) removes trees from swimming pools, sports fields and road carriageways (DBGT ATTR_SP and AC_VEI). The unfiltered set is kept in `trees_unfiltered.bin`, so running the step again gives the same result.

## Local-only editing
The notes and annotation tool (panel, ✏ drawing on facades, N key) is enabled only when the viewer is opened on `localhost` / `127.0.0.1`. On the public Netlify site and on other devices it is removed, and the build publishes no notes.
