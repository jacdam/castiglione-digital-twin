# Map notes and instructions

The viewer can save notes on buildings, zones and points. Each note holds an instruction that the assistant carries out later, when the user asks it to ("eseguili", "run them").

## Writing notes (viewer, "Note e istruzioni" panel)
1. Start the server: `python3 scripts/serve.py`, then open `http://127.0.0.1:8765/outputs/viewer.html`.
2. Pick a tool:
   - **▢ Seleziona edifici**: while a tool is active the left button only selects. To move the map: drag with the **right button**, zoom with the **wheel**, rotate with **Q/E**.
     - click: a single block (or, if it belongs to a group, the whole group);
     - **Ctrl / Cmd / Shift + click**, or the "Selezione multipla" checkbox: add or remove individual blocks;
     - **Alt+click**: the whole building, i.e. every unit with the same DBGT parent;
     - **⧉ Raggruppa** (with a name, for example "Chiesa"): turns the selected blocks into a named group. Groups are listed under the buttons (Seleziona / Rinomina / Sciogli) and saved in `annotations.json` → `groups`. A note on a group records its name in `targets.groups`.
   - **⬠ Disegna zona**: click the vertices. Backspace removes the last one; a double click or Enter finishes the zone.
   - **📍 Punto**: a single point (for example a fountain, a monument, the spot where a photo was taken).
3. Fill in the note:
   - **Titolo**: the title.
   - **Categoria**: building, facade, zone, square, data correction, other.
   - **Foto**: photos from `data/raw/foto/`; hold Cmd/Ctrl to select more than one.
   - **Istruzione**: free text.
4. Press **Salva nota**. In the list, each note can be revisited (**Vai**), edited (**Modifica**) or deleted (**Elimina**).

## Notes on part of a facade (while walking)
In walk mode, press ✏ on mobile (top right) or **N** on a computer.
- **Mobile**: tap the walls to place the vertices of the area, still on the right part of the screen. Dragging still turns the view; the joystick stays in the bottom-left corner.
- **Computer**: press ✏ or **N**; the cursor is freed. Click on the walls to place the vertices; drag with the right button to look; WASD still moves you; Backspace removes the last vertex; Enter or ✓ finishes; Esc cancels.
Then write a title and the instruction, and save.
The note stores `targets.facade = {building, buildings, points: [[E, N, Z]...], normal, viewpoint}`:
- `points` are the area's vertices on the building surface (EPSG:25833 + metres a.s.l.);
- `normal` is the direction the wall faces;
- `viewpoint` is where you were standing, so the assistant knows exactly which piece of which wall you mean.

## Photos
Put the files in `data/raw/foto/<subfolder>/` (`chiesa`, `comune`, `castello`, `piazza`, `altro`; you can create others).
The selector in the note shows them automatically. Use only photos you own or with a licence that allows reuse. Google Street View screenshots cannot be used.

## Where notes are saved
- `data/annotations/annotations.json`: the note list. Coordinates are in **EPSG:25833** (E, N), so they stay valid even when the model is regenerated.
- `data/annotations/annotations.geojson`: the same notes, ready to open in QGIS.

Fields: `id`, `title`, `category`, `text`, `photos[]`, `status` (`da eseguire` → `eseguita`), `targets.buildings[]` (building_id values),
`targets.zone` (E,N vertices), `targets.point`, `camera` (view at the time of saving), `created`, `updated`. When a note has been run, the assistant also adds `result`.

## Running the notes ("eseguili")
The assistant:
1. reads `annotations.json` and processes the notes with `status = "da eseguire"`, in creation order;
2. interprets each instruction on its targets (buildings, zone, point) using the attached photos;
3. puts the changes into reproducible scripts or configuration files, for example `data/annotations/overrides/` or a dedicated script, never into hand-edited outputs;
4. regenerates the affected outputs and checks them in the viewer;
5. sets `status = "eseguita"` and records in `result` what was done and which files changed. If something cannot be done, the note stays `da eseguire`, with the reason in `result`.
