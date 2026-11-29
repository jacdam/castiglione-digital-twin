#!/usr/bin/env bash
# Assemble the static Netlify site in dist/ (same layout as the repo, so relative paths in viewer.html keep working).
# The annotation API of serve.py becomes a read-only snapshot: saving notes is not possible on the deployed site.
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf dist && mkdir -p dist/outputs dist/data/processed dist/api
rsync -a --exclude '.DS_Store' --exclude '*.obj' --exclude 'castiglione_buildings.glb' --exclude 'viewer_v1_buildings_only.html' outputs/ dist/outputs/
cp data/processed/castiglione_buildings.geojson dist/data/processed/
if [ -f data/annotations/annotations.json ]; then cp data/annotations/annotations.json dist/api/annotations.json
else echo '{"annotations": [], "groups": []}' > dist/api/annotations.json; fi
echo '{"photos": [], "folder": ""}' > dist/api/photos.json
du -sh dist
