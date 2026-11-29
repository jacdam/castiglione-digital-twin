#!/usr/bin/env bash
# Assemble the static Netlify site in dist/ (same layout as the repo, so relative paths in viewer.html keep working).
# The annotation tool is local-only (viewer.html enables it only on localhost); the public site ships empty notes.
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf dist && mkdir -p dist/outputs dist/data/processed dist/api
rsync -a --exclude '.DS_Store' --exclude '*.obj' --exclude 'castiglione_buildings.glb' --exclude 'viewer_v1_buildings_only.html' outputs/ dist/outputs/
cp data/processed/castiglione_buildings.geojson dist/data/processed/
# notes are a local-only editing tool: the public site ships no annotations at all
echo '{"annotations": [], "groups": []}' > dist/api/annotations.json
echo '{"photos": [], "folder": ""}' > dist/api/photos.json
du -sh dist
