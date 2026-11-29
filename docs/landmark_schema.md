# Landmark description (JSON) — church, town hall, castle

The assistant cannot see the photos. The visual description is produced by another tool (for example ChatGPT, given the photo) as JSON in this format.
Save one file per building in `data/annotations/overrides/landmarks/<chiesa|comune|castello>.json`.

The position and footprint of each building come from the DBGT (EPSG:25833), and the main facade is already placed facing Piazza Maggiore. The JSON only has to describe **what you see**, in coordinates relative to the photographed facade.

## Conventions
- `x` = horizontal position on the facade as a fraction of its width: 0 = left edge, 1 = right edge, as seen by someone standing in front of it.
- `y` = height in metres from the ground at the foot of the facade.
- Sizes `w` (fraction of the width) and `h` (metres). Estimate metres from known proportions: a door is ~2.2–3 m high, one floor ~3–3.5 m.
- Colours in hex (`#a08c70`).
- If something is not visible or is uncertain, leave it out or set `"confidence": "low"`.

## Schema
```json
{
  "building": "chiesa",
  "photo": "images/chiesa.png",
  "facade_width_m": 24,
  "materials": {
    "wall": {"type": "stone|tuff|plaster|brick", "color": "#8f877c", "texture": "regular blocks|rough masonry|smooth"},
    "trim": {"color": "#c8c0b0"},
    "roof": {"type": "coppi|flat|none", "color": "#9a5a40"}
  },
  "masses": [
    {"name": "nave", "x0": 0.25, "x1": 1.0, "height_m": 14, "top": "gable|flat|battlements|hipped|pyramid", "gable_height_m": 4,
     "depth": "full|shallow", "notes": ""},
    {"name": "bell tower", "x0": 0.0, "x1": 0.22, "height_m": 25, "top": "pyramid", "top_height_m": 3,
     "belfry": {"y": 19, "openings_per_side": 2, "shape": "round arch", "h": 3}}
  ],
  "elements": [
    {"type": "portal", "x": 0.6, "y": 0, "w": 0.12, "h": 4.5, "shape": "round arch|pointed arch|rectangular",
     "frame": {"color": "#c8c0b0", "width_m": 0.4}, "door_color": "#5a3a25", "steps": 3},
    {"type": "window", "x": 0.6, "y": 8, "w": 0.06, "h": 2.4, "shape": "rectangular|round arch|pointed arch|oculus|rose|slit",
     "shutters": "none|green|brown", "grille": false, "repeat": {"count": 1, "dx": 0.0}},
    {"type": "cornice", "y": 13.5, "x0": 0.25, "x1": 1.0, "h": 0.4, "color": "#c8c0b0"},
    {"type": "balcony", "x": 0.5, "y": 4, "w": 0.2, "railing": "iron|stone"},
    {"type": "clock|coat of arms|plaque|flag|bell|lamp", "x": 0.5, "y": 10, "w": 0.05},
    {"type": "battlements", "mass": "tower", "merlon_w_m": 0.8, "gap_m": 0.8, "h": 1.0, "style": "guelph|ghibelline"},
    {"type": "corbels", "mass": "tower", "y": 18, "h": 1.0}
  ],
  "other_sides": "brief description of the sides not in the photo, if known",
  "notes": "anything that does not fit the schema"
}
```

## Prompt for ChatGPT (paste it together with the photo)
> Analyse the photo of this building (Castiglione in Teverina, VT). I need a structured description so a 3D model can be built from it.
> Reply **only** with a JSON in this schema: [paste the schema above].
> Rules: `x` is a fraction of the facade width (0 = left, 1 = right as seen from the front); `y` and `h` are metres from the ground,
> estimated from known proportions (door ≈ 2.5 m, floor ≈ 3.2 m); colours in hex sampled from the photo; list **every** window and opening
> visible, using `repeat` for regular rows; distinguish the masses (bodies with different heights, towers, bell tower);
> mark uncertain parts with `"confidence": "low"`.
