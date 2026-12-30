"""Merge region outputs into one build: stats with continents, regions file, manifest.

Usage: publish.py --work DIR --build BUILD --repo OWNER/NAME --tag TAG [--previous manifest.json] [--rd5 DIR]
       publish.py --terrain-only --work DIR --build BUILD --repo OWNER/NAME --tag TAG --previous manifest.json
--rd5: BRouter rd5 files to release under their own names (E15_N45.rd5); adds files.routing (base URL, lookup version).
Expects in DIR: <ISO>-stats.json and <ISO>-regions.json files, protected-areas-<BUILD>.pmtiles, routes-<BUILD>.pmtiles,
cycling-<BUILD>.pmtiles and bike-lanes-<BUILD>.pmtiles (made by tippecanoe), search-<ISO>-<BUILD>.sqlite.gz for every
country of the stats (search_index.py; files.search; not for "search": false in config/regions.json) and, optional, streets-<ISO>-<BUILD>.sqlite.gz (street_index.py;
files.streets: a country without one keeps its entry of --previous).
<ISO>-missing.json (build_region.py could not read all units) instead of the two JSON files: the country keeps its
statistics, regions and search file of the --previous release; no such release stops the build.
files.terrain is carried over unchanged from --previous: terrain.yml builds the terrain rasters, not weekly.yml.
Writes in DIR: stats-<BUILD>.json, regions-<BUILD>.json, manifest.json.
--terrain-only (terrain.yml): DIR holds the terrain-<ISO>-<BUILD>.pmtiles (build_terrain.py) of the countries whose build
succeeded; writes DIR/manifest.json = --previous with only files.terrain changed: those countries get the new file, every
other country keeps its previous entry (a failed build keeps last month's file).
Asset URLs are versioned and never reused (vault decision "2026-12-08 PMTiles hosting with versioned URLs").
"""
import argparse, glob, hashlib, json, os, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

from check_rd5 import read_rd5  # standard library only, as this module (services.yml imports it)
from search_index import SCHEMA as SEARCH_SCHEMA  # standard library only too
from tile_stats import pmtiles_metadata  # standard library only too

NE_URL = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_admin_0_countries.geojson"
SCHEMA_VERSION = 1
# Countries that the 1:110m file above lacks (TW is CN-TW there): CONTINENT of Natural Earth's 1:10m file (public domain, 2026-12-29), except
# its "Seven seas" islands, which are put to the continent of their SUBREGION there (SC, MU, SH, MV)
SMALL_COUNTRIES = {iso: continent for continent, isos in {
    "Europe": "AD AX FO GG GI IM JE LI MC MT SM VA",
    "Asia": "BH HK MO MV SG TW",
    "Africa": "CV KM MU SC SH ST",
    "North America": "AG AI AW BB BL BM CW DM GD KN KY LC MF MS PM SX TC VC VG VI",
    "Oceania": "AS CK FM GU KI MH MP NF NR NU PF PN PW TK TO TV WF WS",
}.items() for iso in isos.split()}
# App service switches: endpoint URL = on, null = off (Nominatim usage policy). Set by .github/workflows/services.yml
SERVICES = {"reverse_geocode": "https://nominatim.openstreetmap.org/reverse"}
# Manifest key -> file name prefix of the PMTiles files (regions file: bytes per file)
PMTILES = {"protected_areas": "protected-areas", "routes": "routes", "cycling": "cycling", "bike_lanes": "bike-lanes"}


def continents():
    """ISO alpha-2 -> continent from Natural Earth (public domain). Q6: whole country in one continent."""
    with urllib.request.urlopen(NE_URL, timeout=60) as r:
        data = json.load(r)
    out = dict(SMALL_COUNTRIES)
    for f in data["features"]:
        p = f["properties"]
        iso = p.get("ISO_A2_EH") if p.get("ISO_A2") in (None, "-99") else p.get("ISO_A2")
        if iso and iso != "-99":
            out[iso] = p["CONTINENT"]
    return out


def services(previous):
    """Switches in the committed manifest.json win over the defaults, so a data build never turns a service back on."""
    out = dict(SERVICES)
    if previous and os.path.exists(previous):
        with open(previous, encoding="utf-8") as f:
            out.update(json.load(f).get("services") or {})  # "services": null = no switches set
    return out


def set_service(path, name, value):
    """Rewrite only services.<name> in a manifest.json (services.yml), no data build.

    value: an https URL (on) or "off". Off is stored as null, not removed: a removed key would get the default
    (on) again at the next data build."""
    url = None if value == "off" else value
    assert name in SERVICES, name
    # Same rule as the app (DataManifest.serviceUrl): https, a host, no user info, query or fragment.
    u = urllib.parse.urlsplit(url or "")
    assert url is None or (u.scheme == "https" and u.hostname and "@" not in u.netloc and not u.query and not u.fragment
                           and not any(c.isspace() for c in url)), value
    with open(path, encoding="utf-8") as f:
        m = json.load(f)
    m["services"] = {**(m.get("services") or {}), name: url}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=2)


def previous_entry(previous, key):
    """files.<key> of the committed manifest.json, or None (terrain, streets: what this build did not make is kept)."""
    if previous and os.path.exists(previous):
        with open(previous, encoding="utf-8") as f:
            return json.load(f).get("files", {}).get(key)
    return None


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_regions(work, build, isos, name):
    """regions-<build>.json (vault "Offline packs", Regions file): the <ISO>-regions.json of every country in the stats,
    plus the tile bytes of each PMTiles file inside each region's z10 cover. Countries in stats order, each followed
    by its subdivisions."""
    from regions import COVER_ZOOM, cover_bytes, index  # here: services.yml imports this module without shapely
    regions = []
    for iso in isos:
        with open(os.path.join(work, f"{iso}-regions.json"), encoding="utf-8") as f:
            regions += json.load(f)
    for key, prefix in PMTILES.items():
        path = os.path.join(work, f"{prefix}-{build}.pmtiles")
        idx = index(path)
        total = sum(n for _, n in set().union(*idx.values()))  # whole file, identical tiles once
        for r in regions:
            r.setdefault("bytes", {})[key] = cover_bytes(idx, r["cover"])
            assert r["bytes"][key] <= total, (r["code"], key)
        print(f"{key}: {total:,} tile bytes, largest region {max(r['bytes'][key] for r in regions):,}")
    # Checks: one entry per code, every region has a cover and its parent exists
    codes = [r["code"] for r in regions]
    assert len(codes) == len(set(codes)), "duplicate region codes"
    assert all(r["cover"] and (r["parent"] is None or r["parent"] in isos) for r in regions)
    with open(os.path.join(work, name), "w", encoding="utf-8") as f:
        json.dump({"schema_version": SCHEMA_VERSION, "build": build, "cover_zoom": COVER_ZOOM, "regions": regions},
                  f, ensure_ascii=False, separators=(",", ":"))
    print(f"{name}: {len(regions)} regions, {os.path.getsize(os.path.join(work, name)):,} bytes")


def keep_previous(work, previous):
    """Countries with <ISO>-missing.json: writes their stats and regions files from the release of the previous manifest.
    Returns them."""
    isos = [os.path.basename(p)[:-len("-missing.json")] for p in sorted(glob.glob(os.path.join(work, "*-missing.json")))]
    if not isos:
        return isos
    old = {}
    for key in ("stats", "regions"):
        entry = previous_entry(previous, key)
        assert entry, f"units missing for {isos} and no previous release to keep their statistics from"
        with urllib.request.urlopen(entry["url"], timeout=60) as r:
            data = r.read()
        assert hashlib.sha256(data).hexdigest() == entry["sha256"], f"{entry['url']}: wrong SHA-256"
        old[key] = json.loads(data)
    for iso in isos:
        stats = [c for c in old["stats"]["countries"] if c["iso"] == iso]
        regions = [r for r in old["regions"]["regions"] if iso in (r["code"], r["parent"])]
        assert stats and regions, f"units missing for {iso} and the previous release does not have it"
        for name, data in (("stats", stats[0]), ("regions", regions)):
            with open(os.path.join(work, f"{iso}-{name}.json"), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        print(f"::warning::{iso}: units missing in this build, statistics, regions and search file kept from build {old['stats']['build']}")
    return isos


def without_search():
    """Countries that config/regions.json builds without a search file ("search": false); every other one must have it."""
    with open(Path(__file__).parent.parent / "config" / "regions.json", encoding="utf-8") as f:
        return {r["iso"] for r in json.load(f)["regions"] if r.get("search") is False}


def asset(work, base, name):
    """Manifest entry of a release file: name, URL in the release folder base, bytes, SHA-256."""
    path = os.path.join(work, name)
    return {"name": name, "url": base + name, "bytes": os.path.getsize(path), "sha256": sha256(path)}


def terrain(work, build, isos, asset):
    """files.terrain (off-trail shortcuts, vault "Data pipeline" § Terrain-class raster), or None without any file:
    schema = the file format_version, tile_size from the files' metadata (all must agree)."""
    found = {iso: f"terrain-{iso}-{build}.pmtiles" for iso in isos
             if os.path.exists(os.path.join(work, f"terrain-{iso}-{build}.pmtiles"))}
    print(f"terrain: {sorted(found)}; none for {[i for i in isos if i not in found]}")
    if not found:
        return None
    metas = {iso: pmtiles_metadata(os.path.join(work, name)) for iso, name in found.items()}
    assert all(m["iso"] == iso and m["build"] == build for iso, m in metas.items()), metas
    schema, size = {m["format_version"] for m in metas.values()}, {m["tile_size"] for m in metas.values()}
    assert len(schema) == 1 and len(size) == 1, (schema, size)
    return {"schema": schema.pop(), "tile_size": size.pop(), "countries": {iso: asset(n) for iso, n in found.items()}}


def merge_countries(old, new):
    """files.terrain or files.streets after a build: the new countries win, the others keep their old entry, whose URL stays
    valid because releases are never deleted (gap G39). A change of schema or tile size (terrain) drops the old entries
    (one format per manifest: the app reads schema and tile_size once)."""
    if not old or (new and (old["schema"], old.get("tile_size")) != (new["schema"], new.get("tile_size"))):
        return new
    if not new:
        return old
    return {**new, "countries": dict(sorted({**old["countries"], **new["countries"]}.items()))}


_o = {"schema": 1, "tile_size": 256, "countries": {"SK": "old SK", "HU": "old HU"}}  # self-check on every import
assert merge_countries(_o, {**_o, "countries": {"HU": "new HU"}}) == {**_o, "countries": {"HU": "new HU", "SK": "old SK"}}
assert merge_countries(_o, None) == _o and merge_countries(None, _o) == _o and merge_countries(None, None) is None
assert merge_countries(_o, {**_o, "tile_size": 512, "countries": {"HU": 1}}) == {**_o, "tile_size": 512, "countries": {"HU": 1}}


def update_terrain(work, build, base, previous):
    """--terrain-only (terrain.yml): work/manifest.json = previous with files.terrain merged (merge_countries), nothing else
    changed. Looks for the terrain files of the previous manifest's regions; fails when there is none (no release)."""
    with open(previous, encoding="utf-8") as f:
        m = json.load(f)
    new = terrain(work, build, m["regions"], lambda n: asset(work, base, n))
    assert new, "no terrain file built: manifest unchanged, no release"
    m["files"]["terrain"] = merge_countries(m["files"].get("terrain"), new)
    kept = sorted(set(m["files"]["terrain"]["countries"]) - set(new["countries"]))
    print(f"terrain: new files for {sorted(new['countries'])}, previous entry kept for {kept}")
    with open(os.path.join(work, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=2)
    print(json.dumps(m["files"]["terrain"], indent=2))


def streets(work, build, isos, base, previous):
    """files.streets, or None without any entry: the street files of this build, else each country's previous entry. Only a
    previous entry of the current schema is kept."""
    found = [iso for iso in isos if os.path.exists(os.path.join(work, f"streets-{iso}-{build}.sqlite.gz"))]
    if previous and previous.get("schema") != SEARCH_SCHEMA:
        previous = None
    out = merge_countries(previous, {"schema": SEARCH_SCHEMA, "countries": {
        iso: asset(work, base, f"streets-{iso}-{build}.sqlite.gz") for iso in found}} if found else None)
    kept = sorted(set(out["countries"]) - set(found)) if out else []
    print(f"streets: new files for {found}, previous entry kept for {kept}, none for {[i for i in isos if i not in found and i not in kept]}")
    return out


def routing(rd5_dir, base):
    """files.routing for the app (DataManifest.routingBaseUrl): the release folder the rd5 files are uploaded to and their
    lookup version, read from the files (all must agree). The app appends "<name>.rd5" and treats 404 as no data."""
    files = sorted(glob.glob(os.path.join(rd5_dir, "*.rd5")))
    assert files, f"no rd5 file in {rd5_dir}"
    versions = {int(read_rd5(Path(f))[0].split(".")[0]) for f in files}
    assert len(versions) == 1, f"rd5 files of several lookup versions: {versions}"
    print(f"routing: {len(files)} rd5 files, {sum(map(os.path.getsize, files)):,} bytes, lookup version {min(versions)}")
    return {"base_url": base, "lookup_version": versions.pop()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--build", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--previous", help="manifest.json committed on main; its services switches are kept")
    ap.add_argument("--rd5", help="directory of the rd5 files released with this build (adds files.routing)")
    ap.add_argument("--terrain-only", action="store_true", help="terrain.yml: rewrite only files.terrain of --previous")
    a = ap.parse_args()
    base = f"https://github.com/{a.repo}/releases/download/{a.tag}/"
    if a.terrain_only:
        assert a.previous and os.path.exists(a.previous) and not a.rd5, "--terrain-only needs --previous and takes no --rd5"
        update_terrain(a.work, a.build, base, a.previous)
        return

    kept = keep_previous(a.work, a.previous)
    cmap = continents()
    countries = []
    for p in sorted(glob.glob(os.path.join(a.work, "*-stats.json"))):
        with open(p, encoding="utf-8") as f:
            s = json.load(f)
        s["continent"] = cmap.get(s["iso"])
        assert s["continent"], f"no continent for {s['iso']}"
        countries.append(s)
    assert countries, "no region stats"
    isos = [c["iso"] for c in countries]
    assert len(isos) == len(set(isos)), f"duplicate country entries: {isos}"

    conts = {}
    for c in countries:  # countries do not overlap, so continent sums are exact
        k = conts.setdefault(c["continent"], {"continent": c["continent"], "land_area_km2": 0.0, "protected_area_km2": 0.0,
                                               "area_count": 0, "by_category_km2": {}, "countries": []})
        k["land_area_km2"] += c["land_area_km2"]
        k["protected_area_km2"] += c["protected_area_km2"]
        k["area_count"] += c["area_count"]  # areas crossing a border are counted in each country
        for cat, v in c["by_category_km2"].items():
            k["by_category_km2"][cat] = k["by_category_km2"].get(cat, 0.0) + v
        k["countries"].append(c["iso"])
    for k in conts.values():
        k["protected_ratio"] = round(k["protected_area_km2"] / k["land_area_km2"], 6)
        k["complete"] = False  # only some countries built so far

    stats_name = f"stats-{a.build}.json"
    with open(os.path.join(a.work, stats_name), "w", encoding="utf-8") as f:
        json.dump({"schema_version": SCHEMA_VERSION, "build": a.build, "countries": countries,
                   "continents": sorted(conts.values(), key=lambda x: x["continent"])}, f, ensure_ascii=False)

    regions_name = f"regions-{a.build}.json"
    write_regions(a.work, a.build, isos, regions_name)

    files = {key: asset(a.work, base, name) for key, name in (
        ("protected_areas", f"protected-areas-{a.build}.pmtiles"), ("stats", stats_name),
        ("routes", f"routes-{a.build}.pmtiles"), ("cycling", f"cycling-{a.build}.pmtiles"),
        ("bike_lanes", f"bike-lanes-{a.build}.pmtiles"), ("regions", regions_name))}
    files["protected_areas"]["source_layer"] = "protected_areas"
    # routes, cycling, bike_lanes and regions: additive in schema_version 1, older apps ignore unknown keys; source layer =
    # manifest key (regions is JSON, no source layer)
    files["routes"]["source_layer"] = "routes"
    files["cycling"]["source_layer"] = "cycling"
    files["bike_lanes"]["source_layer"] = "bike_lanes"
    if a.rd5:  # additive too (app 0.25.0+); no url/bytes: one entry for many files
        files["routing"] = routing(a.rd5, base)
    # Offline search (vault "70 - Design/71 - Search" §3.2), additive: one file per country of the stats; a missing one
    # fails the build unless the country is configured without search. schema = the search file schema (PRAGMA user_version),
    # not the manifest schema_version
    no_search = without_search()
    old_search = previous_entry(a.previous, "search") or {}
    old_search = old_search["countries"] if kept and old_search.get("schema") == SEARCH_SCHEMA else {}   # never an old file under a new schema
    files["search"] = {"schema": SEARCH_SCHEMA, "countries": {
        iso: old_search[iso] if iso in kept and iso in old_search else asset(a.work, base, f"search-{iso}-{a.build}.sqlite.gz")
        for iso in isos if iso not in no_search}}
    # files.streets: the same shape and schema, a file of its own, so apps that only read files.search never see kind 200.
    # Optional: must never stop a build
    st = streets(a.work, a.build, isos, base, previous_entry(a.previous, "streets"))
    if st:
        files["streets"] = st
    # Terrain rasters (off-trail shortcuts), additive: terrain.yml writes them monthly, a data build keeps them as they are
    t = previous_entry(a.previous, "terrain")
    if t:
        files["terrain"] = t
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "build": a.build,
        "tag": a.tag,
        "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "regions": [c["iso"] for c in countries],
        "files": files,
        "services": services(a.previous),  # additive in schema_version 1: older apps ignore unknown keys
        "attribution": "© OpenStreetMap contributors",
        "licence": "ODbL-1.0",
        "licence_url": "https://opendatacommons.org/licenses/odbl/1-0/",
    }
    with open(os.path.join(a.work, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
