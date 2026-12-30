"""Trial build of the world outside the nine weekly countries (trial-europe.yml, trial_europe.sh). Tables and one parks file, nothing is released.

Usage (from the repo root):
  trial_europe.py plan TAG REGIONS_FILE   trial-europe-<n> = every country, trial-europe-MT-LU-<n> = only these, trial-europe-from18-<n> = the groups of
                                          the config from the 18th on. Prints the job matrix; REGIONS_FILE gets "ISO PATH" per extract (geofabrik_snapshot.sh)
  trial_europe.py files "ISO ISO ..."     one line per extract file: PATH EXTRA(or -; several with commas) ISO:LEVEL [ISO:LEVEL ...]; also writes
                                          work/regions-trial.json for build_region.py --regions
  trial_europe.py concat OUT BIG SMALL    one extract from two, objects that are in both only once
  trial_europe.py own ISO                 keeps only the features that lie in ISO (a small country in a big one's file)
  trial_europe.py overlaps                measure/overlaps.md: land and sea that two countries both have in their boundary
  trial_europe.py publish                 publish.py on work/ without cycling, bike lanes and search files (build "trial")
  trial_europe.py table "ISO ISO ..."     measure/trial.md and trial.json from whatever exists
"""
import glob, json, os, re, sys

from measure_large import OUT, WORK, load, size


def config():
    """({iso: region}, groups) of the nine weekly countries and the trial ones."""
    trial = load("config/trial-europe.json")
    regions = {r["iso"]: r for r in load("config/regions.json")["regions"] + trial["regions"]}
    assert sorted(regions) == sorted(i for g in trial["groups"] for i in g), "every country in exactly one group"
    return regions, trial["groups"]


def extras(r):
    """The extra extracts of a region, always as a list."""
    e = r.get("extra", [])
    return [e] if isinstance(e, str) else e


def plan(tag, regions_file):
    regions, groups = config()
    m = re.fullmatch(r"trial-europe(?:-from(\d+)|((?:-[A-Z]{2})*))-\d+", tag)
    wanted = set() if not m else {i for g in groups[int(m[1]) - 1:] for i in g} if m[1] else set(m[2].split("-")[1:] or regions)
    if not wanted or wanted - set(regions):
        sys.exit(f"{tag}: not trial-europe-<n> or trial-europe-<ISO>-<ISO>-<n> with ISO of {sorted(regions)}")
    jobs = [[i for i in g if i in wanted] for g in groups]
    print("matrix=" + json.dumps([{"part": n, "isos": " ".join(g)} for n, g in enumerate(jobs, 1) if g]))
    print("isos=" + " ".join(i for g in jobs for i in g))
    with open(regions_file, "w") as f:
        for path in sorted({p for i, r in regions.items() if i in wanted for p in (r["geofabrik"], *extras(r))}):
            f.write(f"- {path}\n")


def files(isos):
    regions, _ = config()
    os.makedirs(WORK, exist_ok=True)
    with open(f"{WORK}/regions-trial.json", "w") as f:
        json.dump({"regions": list(regions.values())}, f)
    lines = {}
    for i in isos.split():
        r = regions[i]
        lines.setdefault((r["geofabrik"], ",".join(extras(r)) or "-"), []).append(f"{i}:{r.get('subdivision_admin_level') or 0}")
    for (path, extra), countries in lines.items():
        print(path, extra, *countries)


def concat(out, big, small):
    import osmium
    merge = osmium.MergeInputReader()
    merge.add_file(small)  # in memory; big is streamed in C++ (one Python call per object took 2 h 37 min for the USA)
    reader, writer = osmium.io.Reader(big), osmium.io.Writer(out, osmium.io.Header())
    merge.apply_to_reader(reader, writer)
    reader.close()
    writer.close()


def own(iso):
    path = f"{WORK}/{iso}-features.geojsonseq"
    with open(path, encoding="utf-8") as f:
        lines = [line for line in f if json.loads(line)["properties"].get("countries") == iso]
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(lines)


def overlaps():
    import shapely
    from build_region import ea, km2
    names, shapes = [], []
    for path in sorted(glob.glob(f"{WORK}/*-boundary.wkb")):
        with open(path, "rb") as f:
            shapes.append(shapely.make_valid(ea(shapely.from_wkb(f.read()))))
        names.append(os.path.basename(path)[:2])
    from pyproj import Transformer
    degrees = Transformer.from_crs("EPSG:6933", "EPSG:4326", always_xy=True)
    rows = []
    for a, b in shapely.STRtree(shapes).query(shapes, predicate="intersects").T:
        if a >= b:
            continue
        both = shapely.intersection(shapes[a], shapes[b])
        if km2(both) < 1:  # a border drawn twice
            continue
        parts = sorted((p for p in shapely.get_parts(both) if p.area > 0), key=lambda p: -p.area)[:4]
        where = "; ".join("{:,.0f} at {:.2f},{:.2f}".format(km2(p), *degrees.transform(*p.representative_point().coords[0])[::-1]) for p in parts)
        rows.append((km2(both), f"| {names[a]} {names[b]} | {km2(both):,.0f} | {where} |"))
    with open(f"{OUT}/overlaps.md", "w", encoding="utf-8") as f:
        f.write("\n".join([f"In two of {len(names)} countries, sea included:", "", "| Both | km2 | Largest parts, km2 at lat,lon |", "|---|---|---|",
                           *(r for _, r in sorted(rows, reverse=True))]) + "\n")


def publish():
    import publish as p
    p.PMTILES = {k: v for k, v in p.PMTILES.items() if os.path.exists(f"{WORK}/{v}-trial.pmtiles")}
    p.without_search = lambda: {os.path.basename(s)[:2] for s in glob.glob(f"{WORK}/*-stats.json")}
    asset = p.asset
    p.asset = lambda work, base, name: asset(work, base, name) if os.path.exists(f"{work}/{name}") else {}
    sys.argv = ["publish.py", "--work", WORK, "--build", "trial", "--repo", "trial/none", "--tag", "trial"]
    p.main()


def table(isos):
    import tile_stats
    regions, _ = config()
    known = load("config/units.json")
    steps = {}
    for path in glob.glob(f"{OUT}/*-steps.jsonl"):
        with open(path, encoding="utf-8") as f:
            steps[os.path.basename(path)[:2]] = [json.loads(line) for line in f]
    rows, missing, notes = [], [], []
    for iso in isos.split():
        region = next((s for s in steps.get(iso, []) if s["step"] == "region"), None)
        log = [line for _, line in region["log"]] if region else []
        warnings = [line.split("::", 2)[-1] for line in log if line.startswith("::warning::")]
        notes += warnings
        s = load(f"{WORK}/{iso}-stats.json")
        if not s:
            why = next((line for line in reversed(log) if line.strip() and "peak memory" not in line), "no result of its job")
            missing.append(f"{iso}: {region['result'] if region else 'not built'}: {why}")
            continue
        sea = re.search(r"sea polygons, ([\d,]+) km2, (\d+) faces", "\n".join(log))
        sea_km2, mixed = (int(sea[1].replace(",", "")), int(sea[2])) if sea else (0, 0)
        land, units = s["land_area_km2"], s["subdivisions"]
        if iso not in known:  # to be checked by hand and copied to config/units.json
            notes.append(f'"{iso}": {json.dumps(sorted(u["iso3166_2"] for u in units))}')
        units_land = sum(u["land_area_km2"] for u in units)
        whole = land + sea_km2
        look = [text for bad, text in (
            (not units, "no units"),
            (units and abs(units_land / land - 1) > 0.01, f"units have {units_land / land:.1%} of the land"),
            (not s["area_count"], "no areas"),
            (s["area_count"] and not 0.02 <= s["protected_ratio"] <= 0.5, "protected share"),
            (whole and sea_km2 / whole > 0.5, "more sea than land"),
            (regions[iso]["coastal"] and not sea_km2, "coastal without sea"),
            (mixed > 20, f"{mixed} coast faces unclear"),
            (any("closed with straight lines" in w for w in warnings), "gaps in the border closed"),
            (any("country boundary not usable" in w for w in warnings), "made of its units"),
            (region["skipped_areas"] > 20, f"{region['skipped_areas']} broken areas"),
        ) if bad]
        rels = load(f"{WORK}/{iso}-route-rels.json")
        rows.append({"iso": iso, "areas": s["area_count"], "protected_km2": round(s["protected_area_km2"]), "land_km2": round(land),
                     "share_percent": round(100 * s["protected_ratio"], 1), "sea_percent": round(100 * sea_km2 / whole, 1) if whole else 0,
                     "units": len(units), "routes_in_extract": len(rels) if rels is not None else None, "seconds": round(region["seconds"]),
                     "peak_mib": region["peak_process_mib"], "warnings": len(warnings), "look_at": "; ".join(look)})
    tiles = {}
    for name in ("protected-areas-released", "protected-areas-trial", "routes-trial"):
        path = f"{WORK}/{name}.pmtiles"
        if not size(path):
            continue
        try:
            largest = {}
            for t, _, n in tile_stats.tiles(path):
                z, x, y = tile_stats.zxy(t)
                largest[z] = max(largest.get(z, (0, "")), (n, f"{z}/{x}/{y}"))
            strategies = tile_stats.pmtiles_metadata(path).get("strategies") or []
        except Exception as e:  # a file its step did not finish
            notes.append(f"{name}: {e}")
            continue
        tiles[name] = {"bytes": size(path), "largest": {f"z{z}": largest[z] for z in sorted(largest)},
                       "dropped": {f"z{z}": s for z, s in enumerate(strategies) if set(s) - {"tiny_polygons"}}}
    n = lambda v: "-" if v is None else f"{v:,}" if isinstance(v, (int, float)) else str(v)
    md = [f"## Trial: {len(rows)} of {len(isos.split())} countries", ""]
    md += ["**Missing (not in the files below):**", *(f"- {m}" for m in missing), ""] if missing else []
    if rows:
        md += ["| " + " | ".join(rows[0]) + " |", "|---" * len(rows[0]) + "|", *("| " + " | ".join(map(n, r.values())) + " |" for r in rows), "",
               f"Sum: {sum(r['areas'] for r in rows):,} areas (border areas count in each country), {sum(r['units'] for r in rows):,} units, {sum(r['seconds'] for r in rows):,} s", ""]
    if tiles:
        zooms = sorted({z for t in tiles.values() for z in t["largest"]}, key=lambda z: int(z[1:]))
        md += ["Largest tile, bytes (limit 500,000; a file with dropped features was cut down to it)", "",
               "| Zoom | " + " | ".join(tiles) + " |", "|---" * (len(tiles) + 1) + "|",
               *(f"| {z} | " + " | ".join("{:,} at {}".format(*t["largest"][z]) if z in t["largest"] else "-" for t in tiles.values()) + " |" for z in zooms),
               "| file | " + " | ".join(n(t["bytes"]) for t in tiles.values()) + " |",
               "| dropped | " + " | ".join(json.dumps(t["dropped"]) if t["dropped"] else "no" for t in tiles.values()) + " |", ""]
    md += [f"Stats / regions JSON, bytes: {n(size(f'{WORK}/stats-trial.json'))} / {n(size(f'{WORK}/regions-trial.json'))}", "",
           "| Step | Seconds | Result | Peak memory, MiB | Lowest free memory, MiB | Lowest free disk, GiB |", "|---|---|---|---|---|---|",
           *(f"| {iso} {s['step']} | {s['seconds']:,.0f} | {s['result']} | {n(s['peak_process_mib'])} | {n(s['lowest_free_memory_mib'])} | {s['lowest_free_disk_gib']} |"
             for iso in sorted(steps, key=lambda i: (i != "EU", i)) for s in steps[iso]), "",
           "<details><summary>Warnings, and the units found in countries without a list in config/units.json</summary>", "", "```", *notes, "```", "</details>"]
    with open(f"{OUT}/trial.md", "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    with open(f"{OUT}/trial.json", "w", encoding="utf-8") as f:
        json.dump({"countries": rows, "missing": missing, "tiles": tiles, "notes": notes,
                   "steps": {i: [{k: v for k, v in s.items() if k != "log"} for s in ss] for i, ss in steps.items()}}, f, ensure_ascii=False, indent=1)
    print("\n".join(md))


if __name__ == "__main__":
    commands = {f.__name__: f for f in (plan, files, concat, own, overlaps, publish, table)}
    if len(sys.argv) < 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    commands[sys.argv[1]](*sys.argv[2:])
