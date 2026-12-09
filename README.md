# np-map-data

Weekly data build for the NP Map Android app: protected areas, hiking routes and statistics from OpenStreetMap.

## Output (each build = new GitHub Release `data-<build>`, files never replaced)
| File | Content |
|---|---|
| `protected-areas-<build>.pmtiles` | vector layer `protected_areas`, one feature per OSM object: `category` (Ia, Ib, II, III, IV, V, VI, non_iucn), `osm_id` (w123 / r456), `name`, `name:en/hu/de/sk/cs/pl` |
| `routes-<build>.pmtiles` | vector layer `routes`, z8-z14, one line feature per `route=hiking` / `route=foot` relation: `osm_id` (r123), `name`, `name:en/hu/de/sk/cs/pl`, `ref`, `network` (iwn, nwn, rwn, lwn), `osmc_color` (waycolor of `osmc:symbol`: red, blue, green, yellow, black, white, orange, purple, brown, gray), `distance` (km, from the `distance` tag). Missing value = key absent. `lwn` and routes without a known network only from z10. Ways shared by several routes are repeated in each route |
| `stats-<build>.json` | per country, first-level subdivision (ISO 3166-2) and continent: land area, protected area (overlaps merged), protected ratio, count, area per category (overlap counted in the strictest category), 10 largest areas |
| `manifest.json` | build id, file URLs, sizes, SHA-256 (`files.protected_areas`, `files.routes`, `files.stats`); also committed to `main` so the app can read `https://raw.githubusercontent.com/<owner>/np-map-data/main/manifest.json` |

## How it works
`.github/workflows/weekly.yml` (Mondays 02:00 UTC or manual): for each region in `config/regions.json` it downloads the Geofabrik extract and runs `scripts/build_region.py` (pre-filters the extract with pyosmium, then builds areas, routes and stats). `scripts/merge_features.py` keeps one feature per `osm_id` where extracts overlap at borders, tippecanoe builds the two PMTiles and `scripts/publish.py` writes stats and manifest. Releases are made only from `main`.

Measure without publishing: `gh workflow run weekly.yml --ref <branch> -f dry_run=true` (builds everything, prints sizes, no release, no commit).

## Test
Offline, synthetic data (also run on every pull request by `.github/workflows/test.yml`):
`python tests/make_fixture.py fx.osm && python scripts/build_region.py --pbf fx.osm --iso HU --subdivision-admin-level 6 --out work && python tests/check_fixture.py work`

## Licences
- Data: © OpenStreetMap contributors, Open Database License 1.0 ([DATA-LICENSE.md](DATA-LICENSE.md)). Continent mapping: Natural Earth (public domain).
- Scripts: MIT ([LICENSE](LICENSE)).
