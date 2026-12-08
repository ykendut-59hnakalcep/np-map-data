# np-map-data

Weekly data build for the NP Map Android app: protected areas and statistics from OpenStreetMap.

## Output (each build = new GitHub Release `data-<build>`, files never replaced)
| File | Content |
|---|---|
| `protected-areas-<build>.pmtiles` | vector layer `protected_areas`, one feature per OSM object: `category` (Ia, Ib, II, III, IV, V, VI, non_iucn), `osm_id` (w123 / r456), `name`, `name:en/hu/de/sk/cs/pl` |
| `stats-<build>.json` | per country, first-level subdivision (ISO 3166-2) and continent: land area, protected area (overlaps merged), protected ratio, count, area per category (overlap counted in the strictest category), 10 largest areas |
| `manifest.json` | build id, file URLs, sizes, SHA-256; also committed to `main` so the app can read `https://raw.githubusercontent.com/<owner>/np-map-data/main/manifest.json` |

## How it works
`.github/workflows/weekly.yml` (Mondays 02:00 UTC or manual): for each region in `config/regions.json` it downloads the Geofabrik extract, runs `scripts/build_region.py`, then tippecanoe builds the PMTiles and `scripts/publish.py` writes stats and manifest.

Test without network: `python tests/make_fixture.py fx.osm && python scripts/build_region.py --pbf fx.osm --iso HU --subdivision-admin-level 6 --out work`.

## Licences
- Data: © OpenStreetMap contributors, Open Database License 1.0 ([DATA-LICENSE.md](DATA-LICENSE.md)). Continent mapping: Natural Earth (public domain).
- Scripts: MIT ([LICENSE](LICENSE)).
