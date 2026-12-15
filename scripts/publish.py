"""Merge region outputs into one build: stats with continents, manifest.

Usage: publish.py --work DIR --build BUILD --repo OWNER/NAME --tag TAG [--previous manifest.json]
Expects in DIR: <ISO>-stats.json files, protected-areas-<BUILD>.pmtiles, routes-<BUILD>.pmtiles,
cycling-<BUILD>.pmtiles and bike-lanes-<BUILD>.pmtiles (made by tippecanoe).
Writes in DIR: stats-<BUILD>.json, manifest.json.
Asset URLs are versioned and never reused (vault decision "2026-12-08 PMTiles hosting with versioned URLs").
"""
import argparse, glob, hashlib, json, os, urllib.parse, urllib.request
from datetime import datetime, timezone

NE_URL = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_admin_0_countries.geojson"
SCHEMA_VERSION = 1
# App service switches: endpoint URL = on, null = off (Nominatim usage policy). Set by .github/workflows/services.yml
SERVICES = {"reverse_geocode": "https://nominatim.openstreetmap.org/reverse"}


def continents():
    """ISO alpha-2 -> continent from Natural Earth (public domain). Q6: whole country in one continent."""
    with urllib.request.urlopen(NE_URL, timeout=60) as r:
        data = json.load(r)
    out = {}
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


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--build", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--previous", help="manifest.json committed on main; its services switches are kept")
    a = ap.parse_args()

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

    base = f"https://github.com/{a.repo}/releases/download/{a.tag}/"
    files = {}
    for key, name in (("protected_areas", f"protected-areas-{a.build}.pmtiles"), ("stats", stats_name),
                      ("routes", f"routes-{a.build}.pmtiles"), ("cycling", f"cycling-{a.build}.pmtiles"),
                      ("bike_lanes", f"bike-lanes-{a.build}.pmtiles")):
        path = os.path.join(a.work, name)
        files[key] = {"name": name, "url": base + name, "bytes": os.path.getsize(path), "sha256": sha256(path)}
    files["protected_areas"]["source_layer"] = "protected_areas"
    # routes, cycling and bike_lanes: additive in schema_version 1, older apps ignore unknown keys; source layer = manifest key
    files["routes"]["source_layer"] = "routes"
    files["cycling"]["source_layer"] = "cycling"
    files["bike_lanes"]["source_layer"] = "bike_lanes"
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
