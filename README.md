# np-map-data

Weekly data build for the NP Map Android app: protected areas, hiking and cycling routes, bike lanes and statistics from OpenStreetMap.

## Output (each build = new GitHub Release `data-<build>`, files never replaced)
| File | Content |
|---|---|
| `protected-areas-<build>.pmtiles` | vector layer `protected_areas`, one feature per OSM object: `category` (Ia, Ib, II, III, IV, V, VI, non_iucn), `osm_id` (w123 / r456), `name`, `name:en/hu/de/sk/cs/pl` |
| `routes-<build>.pmtiles` | vector layer `routes`, z8-z13 (detail 13; overzoomed above), hiking/foot routes (`route=hiking` / `route=foot` relations) cut into segments: a segment is a chain of ways with the same routes, and it has one line feature per colour the app draws (`osmc_color`, else the network: routes without a colour are grouped by network, lwn and none together), so routes of the same colour sharing a way are one line and different colours are drawn side by side (`drawn()` in `scripts/route_segments.py`, matching the app's `RouteLayer.kt` / `CyclingLayer.kt`). Properties: `osmc_color` (red, blue, green, yellow, black, white, orange, purple, brown, gray: waycolor of `osmc:symbol`, the symbol colour if the waycolor is black/white, else the `colour` tag, else the Hungarian `jel` tag), `network` (most important of iwn, nwn, rwn, lwn), `ref` (distinct refs joined with `; `), `osm_ids` (`r1,r2`, numeric order), `slot` / `slots` (position from the left looking along the line, and number of colours; absent when only one). Missing value = key absent. A segment runs in the direction of its lowest-id route (west to east where unknown). Colours whose best network is `lwn` or none only from z10; at z8-z9 a segment shows only its other colours, re-slotted. `ref` only from z11, `osm_ids` only from z12 |
| `cycling-<build>.pmtiles` | vector layer `cycling`, same segments and zooms as `routes`, for `route=bicycle` / `route=mtb` relations (not `state=proposed`). One line feature per colour the app draws: bicycle routes by network (icn, ncn, rcn, lcn; no network = lcn), all mtb routes one colour; the tagged colour is ignored and not written. Properties as `routes` without `osmc_color`, plus `route` (`bicycle` or `mtb`, always present) and `name` (distinct names joined with `; `, from z11); `network` is the most important of icn, ncn, rcn, lcn (other values absent). `lcn` and no network only from z10. Order of slots: icn, ncn, rcn, lcn, mtb |
| `bike-lanes-<build>.pmtiles` | vector layer `bike_lanes`, z11-z13 (detail 13; overzoomed above), bike lanes along roads: one line per road way and side, on the road's centre line for the app to offset. Properties: `side` (`left` or `right`, looking along the line), `kind` (`lane`, `track`, `shared_lane`, `share_busway`). From `cycleway:left` / `cycleway:right`, else `cycleway:both`, else `cycleway` (one-way roads: the traffic side, `opposite_*` the other one, both sides with `oneway:bicycle=no`; right-hand traffic). `separate` is left out (mapped as its own cycleway way) |
| `stats-<build>.json` | per country, first-level subdivision (ISO 3166-2) and continent: land area, protected area (overlaps merged), protected ratio, count, area per category (overlap counted in the strictest category), 10 largest areas |
| `manifest.json` | build id, file URLs, sizes, SHA-256 (`files.protected_areas`, `files.routes`, `files.cycling`, `files.bike_lanes`, `files.stats`), service switches (`services`, see below); also committed to `main` so the app can read `https://raw.githubusercontent.com/<owner>/np-map-data/main/manifest.json` |

## How it works
`.github/workflows/weekly.yml` (Fridays 02:00 UTC or manual): for each region in `config/regions.json` it downloads the Geofabrik extract and runs `scripts/build_region.py` (pre-filters the extract with pyosmium, then builds areas, hiking and cycling route member ways and stats). `scripts/merge_features.py` keeps one area per `osm_id` where extracts overlap at borders, `scripts/route_segments.py` joins the regions' route ways into segments (once for `route`, once for `cycling`), tippecanoe builds the four PMTiles and `scripts/publish.py` writes stats and manifest. Releases are made only from `main`.

Measure without publishing: `gh workflow run weekly.yml --ref <branch> -f dry_run=true` (builds everything, prints sizes, no release, no commit).

## Service switches
`manifest.json` has `"services": {"reverse_geocode": "https://nominatim.openstreetmap.org/reverse"}`: the reverse geocoding endpoint the app calls. The app calls it only when the value is a non-empty `https://` URL; missing, `null`, empty, `false` or a non-https value = off. So the service can be turned off or moved (proxy, own instance, paid provider) at any time without an app update, as the [Nominatim usage policy](https://operations.osmfoundation.org/policies/nominatim/) requires.

Without a data build: `gh workflow run services.yml --ref main -f reverse_geocode=off` (or `-f reverse_geocode=https://…`, or Actions → "Service switches"). `off` stores `null` (the key stays, so the next build does not put the default back). It rewrites only `manifest.json` on `main`; the weekly build keeps the committed value (`publish.py --previous manifest.json`).

## Test
Offline, synthetic data (also run on every pull request by `.github/workflows/test.yml`):
`python tests/make_fixture.py fx.osm && python scripts/build_region.py --pbf fx.osm --iso HU --subdivision-admin-level 6 --out work && python tests/check_fixture.py work`

## Licences
- Data: © OpenStreetMap contributors, Open Database License 1.0 ([DATA-LICENSE.md](DATA-LICENSE.md)). Continent mapping: Natural Earth (public domain).
- Scripts: MIT ([LICENSE](LICENSE)).
