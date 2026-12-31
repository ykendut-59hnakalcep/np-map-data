"""Boundary rules of build_region.py on variants of the fixture (tests/make_fixture.py): check_boundaries.py FIXTURE.osm WORK_DIR"""
import json, os, subprocess, sys

import osmium

src, work = sys.argv[1:]
os.makedirs(work, exist_ok=True)
admin = {o.tags["ISO3166-1"] if o.tags["admin_level"] == "2" else o.tags["ISO3166-2"]: (o.id, next(iter(o.members)).ref)
         for o in osmium.FileProcessor(src, osmium.osm.RELATION) if o.tags.get("boundary") == "administrative"}


def build(name, *options, drop_relation=None, drop_way=None, open_way=None, level_4=None, units="tests/units.json", retag={}):
    """Runs build_region.py on the fixture without one relation or way, or with a way cut open. (exit code, stderr, stats)"""
    pbf, out = f"{work}/{name}.osm.pbf", f"{work}/{name}"
    with osmium.SimpleWriter(pbf, overwrite=True) as w:
        for o in osmium.FileProcessor(src):
            if o.type_str() == "r" and o.id in (drop_relation if isinstance(drop_relation, set) else {drop_relation}) or (o.type_str(), o.id) == ("w", drop_way):
                continue
            if o.type_str() == "r" and o.id in retag:
                w.add(o.replace(tags=retag[o.id]))
                continue
            if o.type_str() == "r" and o.id == level_4:
                w.add(o.replace(tags={**dict(o.tags), "admin_level": "4"}))
                continue
            w.add(o.replace(nodes=[n.ref for n in o.nodes][:-1]) if (o.type_str(), o.id) == ("w", open_way) else o)
    r = subprocess.run([sys.executable, "scripts/build_region.py", "--pbf", pbf, "--iso", "HU", "--subdivision-admin-level", "6",
                        "--units", units, "--regions", "tests/regions.json", "--out", out, *options], capture_output=True, text=True, encoding="utf-8")
    stats = f"{out}/HU-stats.json"
    return r.returncode, r.stderr, json.load(open(stats, encoding="utf-8")) if os.path.exists(stats) else None


code, log, whole = build("whole")
assert code == 0 and "boundary not read" not in log and "units" not in log.replace("admin units", "").replace(", 2 units", ""), log
# country relation gone, or there but without its way (territories outside the extract): the units replace it, same statistics
for name, args in (("no-country", {"drop_relation": admin["HU"][0]}), ("country-way", {"drop_way": admin["HU"][1]})):
    code, log, stats = build(name, **args)
    assert code == 0 and "::warning::HU: country boundary not usable, the union of its 2 units" in log, log
    assert stats == whole, name
assert "1 of 1 member ways are not in the extract (first: w" in log, log
# units on two admin levels
code, log, stats = build("two-levels", "--subdivision-admin-level", "4,6", level_4=admin["HU-BB"][0])
assert code == 0 and stats == whole and "{4: 1, 6: 1}" in log, log
# without a list of the units a missing country still stops the build
with open(f"{work}/none.json", "w") as f:
    f.write("{}")
code, log, stats = build("no-list", drop_relation=admin["HU"][0], units=f"{work}/none.json")
assert code and stats is None and "no admin_level=2 boundary" in log and 'read: ["HU-AA", "HU-BB"]' in log, log
# trials: only a warning, the units found are used
code, log, stats = build("no-list-warn", "--warn-units", drop_relation=admin["HU"][0], units=f"{work}/none.json")
assert code == 0 and stats == whole, log
# a missing or broken unit: map files yes, statistics and regions no (publish.py keeps the previous ones); the reason is printed
for name, args, why in (("no-unit", {"drop_relation": admin["HU-BB"][0]}, "No boundary relation with these codes"),
                        ("open-unit", {"open_way": admin["HU-BB"][1]}, "does not close at 47.00000,20.00000; 48.00000,20.00000")):
    code, log, stats = build(name, **args)
    assert code == 0 and stats is None and "::warning::HU: 1 of 2 units missing" in log and why in log, log
    assert json.load(open(f"{work}/{name}/HU-missing.json")) == ["HU-BB"] and not os.path.exists(f"{work}/{name}/HU-regions.json")
    assert all(os.path.getsize(f"{work}/{name}/HU-{f}") for f in ("features.geojsonseq", "route-ways.geojsonseq", "search.jsonl"))
    code, log, stats = build(name + "-warn", "--warn-units", **args)
    assert code == 0 and [s["iso3166_2"] for s in stats["subdivisions"]] == ["HU-AA"] and stats["land_area_km2"] == whole["land_area_km2"], log
    code, log, stats = build(name + "-closed", "--close-gaps", "120", **args)   # the straight line is the missing side
    assert (stats == whole) == (name == "open-unit") and ("closed with straight lines: 1 gaps, 111 km" in log) == (name == "open-unit"), log
# no unit and no country: nothing to build from
code, log, stats = build("nothing", "--warn-units", drop_relation=set(r for r, _ in admin.values()))
assert code and "no admin_level=2 boundary" in log, log
# sea share per country: the fixture has 5 %
for sea_max, ok in ((0.01, False), (0.06, True)):
    with open(f"{work}/regions.json", "w") as f:
        json.dump({"regions": [{"iso": "HU", "coastal": True, "sea_max": sea_max}]}, f)
    code, log, stats = build(f"sea-{sea_max}", "--regions", f"{work}/regions.json")
    assert (code == 0) == ok and ("broken coastline" in log) != ok, log
# landlocked: a coastline tag is ignored
with open(f"{work}/regions.json", "w") as f:
    json.dump({"regions": [{"iso": "HU", "coastal": False, "coastline": False, "sea_max": 0.01}]}, f)
code, log, stats = build("no-coastline", "--regions", f"{work}/regions.json")
assert code == 0 and stats["land_area_km2"] > whole["land_area_km2"], log
# units tagged boundary=disputed are read only with "disputed" in the config; the country relation with that tag never (Palestine)
disputed = {admin[code][0]: {"boundary": "disputed", "admin_level": "6", "ISO3166-2": code, "type": "boundary", "name": name}
            for code, name in (("HU-AA", "West"), ("HU-BB", "East"))}
with open(f"{work}/regions.json", "w") as f:
    json.dump({"regions": [{"iso": "HU", "coastal": True, "disputed": True}]}, f)
code, log, stats = build("disputed", "--regions", f"{work}/regions.json",
                         retag={**disputed, admin["HU"][0]: {"boundary": "disputed", "ISO3166-1": "HU", "type": "boundary", "name": "Testland"}})
assert code == 0 and stats == whole and "the union of its 2 units" in log, log
code, log, stats = build("disputed-ignored", "--warn-units", retag={admin["HU-BB"][0]: disputed[admin["HU-BB"][0]]})
assert code == 0 and stats["land_area_km2"] == whole["land_area_km2"] and [s["iso3166_2"] for s in stats["subdivisions"]] == ["HU-AA"], log
print("boundaries ok")
