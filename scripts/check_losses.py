"""Stop a data build when a large protected area of the previous release is gone (2027-01-01: the Danube Delta reserve,
4,525 km2, was dropped after a tag edit and the release went out without it).

Usage: check_losses.py PREVIOUS_STATS.json FEATURES.geojsonseq [--allow "r123 w456" | --allow all]
PREVIOUS_STATS: stats-<build>.json of the release on main; its "largest" lists (ten per country and subdivision) are the
areas watched, so a large area that is not in the top ten of any unit is not. FEATURES: all areas of this build
(merge_features.py). An area is still there when an area with its osm_id or its name has at least half its size
(mappers replace objects). Countries without any area in this build's "countries" are not compared (taken out of the config).
Exit code 1 and one line per lost area; --allow = losses somebody has looked at and accepts.
"""
import argparse, json, re, sys

MIN_KM2 = 100


def watched(stats):
    """{osm_id: (iso, name, area_km2)} of the areas of at least MIN_KM2 in the largest lists."""
    return {a["osm_id"]: (c["iso"], a.get("name"), a["area_km2"])
            for c in stats["countries"] for unit in [c, *c["subdivisions"]]
            for a in unit["largest"] if a["area_km2"] >= MIN_KM2}


def lost(old, features):
    """The entries of watched() without a successor in features (property dicts of this build)."""
    size, isos = {}, set()
    for p in features:
        isos.update(p.get("countries", "").split(","))
        for key in (p["osm_id"], p.get("name")):
            if key:
                size[key] = max(size.get(key, 0), p.get("area_km2", 0))
    return {i: a for i, a in old.items() if a[0] in isos and max(size.get(i, 0), size.get(a[1], 0)) < a[2] / 2}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("previous")
    ap.add_argument("features")
    ap.add_argument("--allow", default="")
    a = ap.parse_args()
    allow = set(re.split(r"[\s,]+", a.allow.strip())) - {""}
    with open(a.previous, encoding="utf-8") as f:
        old = watched(json.load(f))
    with open(a.features, encoding="utf-8") as f:
        gone = lost(old, (json.loads(line)["properties"] for line in f))
    print(f"{len(old)} areas of at least {MIN_KM2} km2 in the previous release, {len(gone)} lost")
    for i, (iso, name, km2) in sorted(gone.items(), key=lambda x: -x[1][2]):
        ok = "all" in allow or i in allow
        print(f"::{'warning' if ok else 'error'}::{iso}: {name or 'area without a name'} ({i}, {km2:,.0f} km2) is missing or less than half its size"
              + (", accepted" if ok else ""))
    if "all" not in allow and gone.keys() - allow:
        sys.exit("No release: the app keeps the previous data. Find out why the areas are gone; if that is right, run this "
                 "workflow by hand with their ids in accept_losses.")


if __name__ == "__main__":
    main()
