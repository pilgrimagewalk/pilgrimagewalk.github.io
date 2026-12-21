# Pilgrimage Route Map

Displays the walking route and visited pins on `index.html` using **Leaflet + OpenStreetMap**, fed automatically from Google My Maps via GitHub Actions (no API key required).

## How it works
1. **Source:** Google My Maps public KML export:
   `https://www.google.com/maps/d/kml?forcekml=1&mid=129433ybTJqXHOs-b_ZfS3I4_tRbnLVk`
2. **Automation:** `.github/workflows/update-map.yml` runs nightly at **02:00 UTC** (and manually via **Actions → Update pilgrimage map → Run workflow** in GitHub / Android app).
3. **Conversion:** `scripts/build_route.py` downloads the KML, strips unwanted layers, simplifies dense route points (Douglas–Peucker), and writes `assets/data/route.geojson`.
4. **Commit:** The Action commits `assets/data/route.geojson` only if changed, triggering a GitHub Pages rebuild.
5. **Display:** `index.html` loads Leaflet 1.9.4 and fetches `assets/data/route.geojson` into `#pilgrimageMap`.

## Key files
- `.github/workflows/update-map.yml` — schedule & download/commit workflow
- `scripts/build_route.py` — KML filter, line simplifier, and GeoJSON converter
- `assets/data/route.geojson` — generated map data (do not edit manually)
- `index.html` — Leaflet setup, popups, and route auto-zoom
- `css/styles.css` — `#pilgrimageMap` layout, tile shadow reset, optional earthy filter

## Layer rules (in `scripts/build_route.py`)
- **Excluded:** `Memorials`, `European Marian Network`, `KZ Camp`
- **Included (lines + pins):** `Visited`, `master.kml`, `Amettes-2024.kml`, and any other new layer
- **Included (lines only):** layers starting with `Directions from`

## Notes for future tweaks
- **Route detail vs file size:** adjust `SIMPLIFY_TOLERANCE` in `scripts/build_route.py` (default `0.0005` ≈ 50 m).
- **Opening zoom:** `index.html` fits bounds to route *lines only* so distant pins don't zoom the map out across Europe.
- **If the Action fails:** check the Google Map is still public, and verify repo **Settings → Actions → General → Workflow permissions** allows read/write.
- **Optional map shading:** comment out `#pilgrimageMap .leaflet-tile-pane` in `css/styles.css`.