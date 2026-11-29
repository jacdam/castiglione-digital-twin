# Sources, endpoints, findings and limitations

All data was downloaded by `scripts/01_download.py` (plus the LiDAR sampler in `05_sample_lidar.py`).
Raw files are kept unchanged in `data/raw/`.

## A. Regione Lazio — DBGT 2020, scale 1:5,000 (CC BY 4.0) — **primary source**
- The catalogue page is a GeoNode *document*. Its `/documents/1160/download` endpoint returns HTTP 500.
  The `doc_url` found through the GeoNode API (`/api/v2/documents/1160`) points to a File Browser instance
  at `https://geoportale.regione.lazio.it/cartografia/files/2020_DBGT_5K_SHP/`. That instance uses `noauth`,
  so an anonymous token from `POST /cartografia/api/login` is enough to download
  `/cartografia/api/raw/2020_DBGT_5K_SHP/Castiglione in Teverina.zip` (89 MB, 190 shapefiles, EPSG:25833).
- Specification: `data/raw/docs/DBGT_Lazio_specifica.pdf` (372 pp.).
- **Findings (verified on the actual data):**
  - `UN_VOL` (volumetric units, 1,827): Polygon Z.
    - `UN_VOL_QE` is the *extrusion elevation*, i.e. the **eaves level** (*quota di gronda*, spec §02010107).
    - `UN_VOL_AV` is the height of the unit in metres.
    - In this shapefile export the ring Z equals `UN_VOL_QE` (flat at the top), **not** the base as the specification
      describes.
    - 45 units have `QE = -91` and `AV = 0` (missing values).
  - `EDIFC_CR_EDF_IS` and `EDI_MIN_CR_EDF_IS` are Polygon Z footprints whose vertices lie on the ground-contact line.
    `UN_VOL_QE − min(parent ground Z)` matches `UN_VOL_AV` with a median residual of 0.00 m, which confirms that
    QE is the eaves level and that the ground comes from the parent's base ring.
  - Attribute tables (`EDIFC`, `EDIFC_EDIFC_USO`, `EDI_MIN`, …) cover the whole region and are joined on `CLASSREF`.
  - `ELE_CP` (roof elements, 118) contains only type 07 (canopy/shelter). DBGT has **no ridge or pitched-roof
    geometry** for this municipality.
  - `LIM_COM` is empty. The boundary comes from the `geonode:limiti_comunali` WFS layer (filter `comune_ist='056018'`), area 19.88 km².
  - Terrain: `PT_QUO` (5,121 spot heights), `CV_LIV` (4,011 contours, 5 m), `BRK_LN`.
- `2002_2003_DTM_5MT_DXF`: 5 m DTM in DXF form (≈50 MB per tile). Inspected but not used, because it is older than the 2020 DBGT and the LiDAR.
- `2020_DBGT_5K_STL`: region-wide SpatiaLite files (several GB). Not needed, since the municipal SHP package is complete.

## B. Agenzia delle Entrate — cadastral cartography (CC BY 4.0)
- INSPIRE WFS `CP:CadastralParcel` and `CP:CadastralZoning` only. **There is no building layer.** Buildings
  (`fabbricati`) are published only as WMS raster. The metadata lists no bulk download.
- 4,020 parcels in 22 fogli, downloaded as 0.01° tiles in EPSG:6706 (lat/lon order), then deduplicated on
  `nationalCadastralReference`. The service intermittently returns "Richiesta non valida"; the script retries in several passes.
- Used as a complementary reference layer (`base.gpkg:cadastre_parcels`), not as a height source.

## C. MASE (ex-MATTM) Piano Straordinario di Telerilevamento — LiDAR Lazio
- The prompt's assumption is partly wrong. The **1 m grids (DTM, DSM first, DSM last; "bacini e aree critiche")
  cover about 83 % of the municipal bbox, including the inhabited area**. The 2 m (coastal) grids have no coverage.
- Access: the WCS publishes no coverages, the WMS returns only stretched RGB, and the ArcGIS REST `export` returns
  dead links. The working method is ArcGIS REST **`identify`** on
  `http://www.pcn.minambiente.it/arcgis/rest/services/dtm/LiDAR_Lazio/MapServer`, layers 2, 5 and 8, which returns
  true float pixel values. Up to 16 interior points per footprint are sampled (−0.75 m buffer) and cached in
  `data/intermediate/lidar_samples.sqlite`.
- The service SR is EPSG:32633. WGS84 and ETRS89 UTM differ by less than 1 m, so they are treated as identical.
- Survey date: about 2008–2012, much older than the 2020 DBGT (limitation).

## D. OpenStreetMap (© OpenStreetMap contributors, ODbL 1.0)
- Overpass returned 406 and then 502 because the server was at capacity. The Geofabrik `centro-latest.osm.pbf` was used instead.
- 116 buildings in the municipality: 9.5 % of the DBGT built area. **No** `height`, `building:levels` or `roof:*` tags.
  10 footprints with less than 20 % DBGT overlap were added as OSM-only objects (9 after clipping).

## E. Other
- Copernicus DEM GLO-30 (tile N42 E012, AWS open data): a 30 m **DSM**, used only as a last-resort ground fallback.
- Ortho: AGEA 2023 COG (39 GB) exists in the Lazio repository (`TMP/2023_AGEA_VISIBILE_COG.tif`). It was not
  downloaded (size); a future step could read it with HTTP range requests (COG) for texturing.
- No public LiDAR point cloud (LAS/LAZ) was found for this area.

## Coordinate systems and datums
- Working CRS **EPSG:25833** (ETRS89 / UTM 33N), the native CRS of DBGT. OSM (EPSG:4326) and cadastre (EPSG:6706)
  are reprojected with pyproj/PROJ.
- Heights are orthometric (m a.s.l., Italian levelling datum *Genova 1942*) for both DBGT and the LiDAR.
  Copernicus heights are EGM2008, which agrees with them to within about 1 m here.
- Meshes use a local origin (`outputs/origin.json`) and glTF Y-up axes: x = east, y = up, z = −north.

## Height method hierarchy (as implemented)
| Level | `height_method` | Rule | Confidence |
|---|---|---|---|
| L1 | `L1_measured_dbgt_photogrammetry` | eaves = `UN_VOL_QE`; ground = parent 3D base ring | 0.9 |
| L2 | `L2_derived_lidar_ndsm` | eaves = median DSM_last inside footprint; vegetation flagged by DSM_first − DSM_last > 1 m | 0.3–0.8 |
| L3 | `L3_attribute_osm_*` | OSM height or levels × 3 m (not triggered: no tags) | 0.4–0.5 |
| L4 | `L4_estimated_typology` | 2.5 m for sheds/minor buildings, 6 m otherwise | 0.15 |

Roof: ridge from LiDAR (`dsm_max − eaves`, clipped to 0.5–6 m) when the footprint has LiDAR samples
(`pitched_lidar`/`flat_lidar`). Otherwise `gabled_assumed`: a 30 % pitch on the short side of the minimum rotated
rectangle. **Assumed roofs are approximations**, labelled in `roof_shape` and `roof_height_method`.
Roof geometry in the mesh is a hipped "lifted inset" (an approximation of a straight skeleton).

## Known limitations / blockers (run of 2026-11-28)
- PCN LiDAR `identify` throughput: ~11 pt/s at first, then the service degraded to ~60 s per request and 502s.
  Sampling stopped at 1,625 of 1,836 footprints (88.5 %). The other 211 (3.4 % of the built area) have no LiDAR.
  Rerun `05_sample_lidar.py` (optionally `LIDAR_WORKERS=2`) to resume, then rerun 06–08.
- LiDAR epoch (~2008–2012) predates DBGT updates. 92 DBGT units show bare ground in the LiDAR
  (`qc_flags: lidar_bare_ground:*`): new builds or footprint changes. For those, DBGT heights take priority.
- Floor counts are **derived** (height / 3.0 m). No source in this area records storeys (OSM has no
  `building:levels`; DBGT has no storey attribute).
- Roof shapes are inferred from the spread of LiDAR surface samples, not from vectorised roof planes. The mesh roof
  is a generic hipped approximation, even when the real roof is gabled.
- Terrain mesh: a TIN from DBGT spot heights, contours and breaklines (1:5,000 accuracy, ±1–2 m). The 1 m LiDAR DTM
  cannot be bulk-downloaded through the public services.

## Map enrichment (scripts 09–10)
DBGT 2020 layers used, with their codes (domains taken from the specification):

| Theme | DBGT layer(s) | What goes into the map |
|---|---|---|
| Roads | `AC_VEI_*_SR` (zone: carriageway / piazza 0204 / parking 0301 / private yard 0307; paved vs unpaved), `AR_STR_*_SR`, `EL_STR` | Coloured road surfaces |
| Pedestrian | `AC_PED_*_SR` (sidewalk 01, stairs 06, pedestrian-only 09) | Sidewalks, stairs, pedestrian areas |
| Minor roads | `AR_VMS_*_SR`, `EL_VMS` (cart tracks, mule tracks, footpaths) | Unpaved tracks and paths |
| Courtyards / urban greenery | `AATT`, `AR_VRD` (garden, lawn, tree-lined area, flower bed) | Coloured areas; trees in gardens |
| Agriculture | `CL_AGR` (vineyards 01, orchards 02, olive groves 04, meadows 05, arable land 07), `PS_INC` | Colours; vine rows drawn in the texture; olive and fruit trees |
| Woods | `BOSCO` (conifers 01, broadleaf 02, scrub 04) | Colours plus 3D trees |
| Real trees | `ALBERO` (2,754 single trees), `FIL_AL` (38 tree rows) | 3D trees at their exact position |
| Walls / fences | `MU_SOS` (retaining walls, with top elevation), `MU_DIV` (walls; historic walls 06/01), `EL_DIV` (fences 13/02, hedges 19) | 3D walls, fences and hedges |
| Infrastructure | `PONTE` (12 bridges), `PALO` (196 power poles) | 3D |
| Water | `SP_ACQ`, `INVASO`, `ALVEO`, `AB_CDA`, `EL_IDR` | Water surfaces and watercourses |
| Terrain | `PT_QUO` (ground-level points only), `CV_LIV`, `BRK_LN`, `SCARPT`, road/courtyard edges, building base rings | Terrain TIN, resampled to 2.5 m (centre) / 5 m / 10 m |

- **Terrain checked against the 1 m LiDAR DTM** (23,598 independent points): median difference +0.07 m, MAD 0.41 m, 6 % of points differ by more than 2 m.
- **Street names**:
  - Neither DBGT 2020 nor OSM has them: OSM names only 6 of 107 road segments in the municipality.
  - Source used: **ANNCSU** (national register of streets and house numbers, Agenzia Entrate/ISTAT, open data),
    `https://anncsu.open.agenziaentrate.gov.it/age-inspire/opendata/anncsu/getds.php?INDIR_LAZI`, which lists 98 official streets and 2,020 house numbers.
  - ANNCSU limitation: 1,838 house numbers have **placeholder coordinates** (two points shared by dozens of streets). Only the
    182 house numbers with real coordinates were used to name the DBGT network, giving 40 % of km named. Streets without
    a reliable position still appear in the search, shown in grey.
- **Simulated trees**: inside woods, olive groves, orchards and gardens, positions are generated on a jittered grid with a fixed
  seed. The *zones* are real; the individual *trees* are not.

## Visual detail (scripts 11–13)
- **AGEA 2023 orthophoto** (Regione Lazio, 20 cm, RGB + alpha), file `TMP/2023_AGEA_VISIBILE_COG.tif`, 39 GB COG.
  - It is read **remotely** through HTTP range requests (GDAL `/vsicurl/`, anonymous `X-Auth` token). Only the tiles for the municipality are fetched: 129 chunks, 207 MB, at 25 cm/px in built-up areas and 1 m/px elsewhere.
  - The image is hazy (shadows at about 50/255). Global levels are computed from the urban chunks, and the same grading is applied to terrain textures and roofs.
- **Roof colour (observed)**:
  - Median of the photo pixels inside the footprint, shrunk by 0.6 m.
  - Shadows and vegetation are excluded.
  - Saturation is then boosted for display (×2.2): from above, tiles look paler than they do from the street.
  - Result: 1,724 roofs `ok`, 112 partly covered by trees or shadow.
- **Wall colour (stylised)**: a tuff/stucco/ochre palette with per-building variation. **No open facade data exists**; this is not observed.
- **Roofs**:
  - Gabled roof along the long axis of the minimum rotated rectangle.
  - Height comes from LiDAR or an estimate, as before.
  - 35 cm eaves overhang, gable walls in the wall colour.
  - Flat roofs get a 0.6 m parapet.
- **Urban dressing (stylised objects, real positions or areas from the DBGT)**:
  - Parking areas (AC_VEI zone 0301): 2.5×5 m stall lines painted on the ground and 84 parked cars at about 45 % occupancy; tree rows on parking areas over 300 m².
  - Flower beds (AR_VRD 04): raised bed with kerb and flowers.
  - Gardens (AR_VRD 01): hedges on edges away from buildings, shrubs and flowers.
  - Pools (ATTR_SP 01): 50 basins with water and coping.
  - Sports fields: pitch markings.
  - Sidewalks (AC_PED 01): kerbs.
  - Street lamps: 598, every 28 m on named urban roads.
  - Benches: in squares and pedestrian areas.
  - Cars, lamps and benches are illustrative. The DBGT does not record the actual street furniture.

## Photo analysis (scripts 14–16) and the photo-free ground
- **Default view without the photo**: ground drawn only from DBGT classes, using procedural textures for asphalt, paving, gravel, grass and woods. Added on top: kerb shadow and white edge lines on carriageways at least 5 m wide, the detected markings, parking stalls and sports-field markings. The AGEA photo can be turned back on from the panel for comparison.
- **Detection on the AGEA 2023 ortho**: classical methods (thresholds, morphology), no pre-trained model.
  - **Cars**: 419 candidates on paved areas. Blobs of 3.3–5.8 × 1.4–2.5 m with strong contrast against the local pavement.
    - Estimated false positives: about half. Only about 50 % are aligned with the street, against 35 % expected at random. Accepted at the user's request ("if in doubt, put it in").
    - Orientation is snapped to the street axis when within 25°. Strongly coloured cars keep their observed colour.
    - Another 45 random cars sit in parking areas where nothing was detected.
  - **Vegetation outside DBGT green areas**: 16,043 canopies found with the excess-green index (2G−R−B), not on buildings, from the 25 cm photo.
    - They become 47,757 trees (crown sized to the canopy), 7,060 shrubs and 1,909 hedges (narrow, elongated canopies).
  - **Road markings**:
    - Method: white top-hat filter on the native 20 cm photo, then pixels that are bright, thin and unsaturated.
    - Kept: 385 lines parallel to the street axis (≥ 1.5 m) plus stalls in parking areas.
    - Crossings: 19 zebra crossings (≥ 3 parallel bars, aligned with traffic, within 6 m of the street axis), redrawn clean (3 m deep band, 0.5 m bars).
  - **Limitation**: AGEA 2023 is hazy and only 20 cm. Thin lines (12–15 cm) are barely visible, so many real markings were missed. Centre lines were not detected systematically.

## Architecture (script 18) — stylised, generic
- **Archetypes from the DBGT**:
  - Use 05 *luogo di culto*, overlapping the OSM church → **church** (10 units). Stone walls, tall arched windows, steeper roof (≥ 3 m), bell tower with belfry and spire on the tallest unit.
  - Use 0201 *municipio* → **town hall** (4 units). Balcony on the street front, 3 Italian flags, clock under the eaves.
  - Type *torre* → **tower**. Tuff stone, corbels and battlements.
  - Type *rudere/monumento* → **ruin**. Battlements, no roof.
  - Use 0801 → **industrial**. Band windows, sheet-metal roof.
  - Minor buildings → **outbuilding**.
  - Everything else → **house**, in 5 variants: tuff, ochre, pink, cream, stone.
- **Facades**:
  - One bay every 3.2 m, one floor every 3 m of measured height.
  - Windows with green shutters (persiane) on every floor.
  - On the wall facing the nearest street (outward normal towards the street): a **front door** in the middle bay. Some ground-floor shop or garage openings.
  - Party walls (≤ 0.4 m from another building) and walls < 2.5 m are blind.
- **Roofs**: clay-tile (coppi) texture on every pitched roof (2 m tile along the slope). Terraces on flat roofs, sheet metal on industrial roofs.
- **No "castello" in the DBGT** for the town centre. The *Rocca* is represented by the 20.8 m tower (CTV_00011, DBGT type *torre*) next to the town hall. Streets "Via della Rocca" and "Piazza del Castello" exist in ANNCSU, but only with placeholder coordinates.
- **Performance**: building parts are merged by material when loaded (few draw calls). There is distance LOD for terrain, trees and props, plus adaptive resolution. Measured in Chrome at 1440×900 on Intel Iris Plus: ~30 fps in walk mode.
