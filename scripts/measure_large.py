"""Measure the weekly build's steps for one large country (measure_large.sh, measure-large.yml). Nothing is released.

Usage (from the repo root; numbers go to measure/, data stays in work/):
  measure_large.py step ISO NAME UNTIL MAX CMD...  run CMD and record seconds, result, peak memory, lowest free disk and its
                                                 log lines with their second; killed at minute UNTIL of the job (env
                                                 JOB_START) or after MAX minutes (0 = no own limit). Exit code of CMD, 124 = time limit
  measure_large.py weekly NAME [TRIAL.json]      print the script of that step of weekly.yml (run here unchanged; with a file,
                                                 its "maxzoom" replaces -zg, its "options" are added, its "filter" replaces -j)
  measure_large.py files ISO BUILD               stats and regions JSON as publish.py writes them
  measure_large.py report ISO                    measure/<ISO>.json and measure/<ISO>.md from whatever exists
  measure_large.py estimate FILE.json [...]      the world by extract size, from these reports and the nine countries
"""
import glob, json, os, re, resource, shlex, shutil, signal, subprocess, sys, textwrap, threading, time

import tile_stats

WORK, OUT = "work", "measure"
GIB = 2 ** 30


def step(iso, name, until, limit, *cmd):
    os.makedirs(OUT, exist_ok=True)
    start = time.time()
    deadline = float(os.environ["JOB_START"]) + float(until) * 60
    if float(limit):
        deadline = min(deadline, start + float(limit) * 60)
    print(f"::group::{iso} {name}", flush=True)
    lines = []
    # oom_score_adj: when memory runs out the kernel ends this step, not the runner (which would lose every number)
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True,
                         env={**os.environ, "PYTHONUNBUFFERED": "1"}, preexec_fn=lambda: open("/proc/self/oom_score_adj", "w").write("1000"))

    def read():
        for line in p.stdout:
            print(line, end="", flush=True)
            lines.append([round(time.time() - start, 1), line.rstrip()[:600]])

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    disk, memory, filtered, filter_end, killed = float("inf"), float("inf"), 0, None, False
    while True:
        disk = min(disk, shutil.disk_usage(".").free)
        memory = min(memory, int(re.search(r"MemAvailable:\s+(\d+)", open("/proc/meminfo").read())[1]) * 1024)
        for f in glob.glob(f"{WORK}/{iso}-filtered.osm.pbf"):  # build_region.py's filter writes it, then reads it
            try:
                st = os.stat(f)
            except FileNotFoundError:
                continue
            filtered, filter_end = max(filtered, st.st_size), round(st.st_mtime - start, 1)
        try:
            p.wait(1)
            break
        except subprocess.TimeoutExpired:
            if time.time() > deadline:
                killed = True
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()
                break
    reader.join(10)
    code = 124 if killed else p.returncode
    rec = {"step": name, "seconds": round(time.time() - start, 1), "exit": code,
           "result": "ok" if code == 0 else "time limit" if killed else "killed (memory?)" if code in (-9, 137) else f"failed (exit {code})",
           "peak_process_mib": round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024),
           "lowest_free_memory_mib": round(memory / 2 ** 20), "lowest_free_disk_gib": round(disk / GIB, 1),
           "skipped_areas": sum(line.startswith("skip area") for _, line in lines), "log": lines}
    if filtered:
        rec.update(filter_seconds=filter_end, filtered_bytes=filtered)
    with open(f"{OUT}/{iso}-steps.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print("::endgroup::")
    print(json.dumps({k: v for k, v in rec.items() if k != "log"}), flush=True)  # also in the log, if the runner is lost later
    return code if code >= 0 else 128 - code


def weekly(name, trial_file=None):
    with open(".github/workflows/weekly.yml", encoding="utf-8") as f:
        m = re.search(rf"^      - name: {re.escape(name)}\n(?:        .*\n)*?        run: \|\n((?:          .*\n|\n)+)", f.read(), re.M)
    if not m or "${{" in m[1]:
        sys.exit(f'weekly.yml: no step "{name}" that can run outside the workflow')
    script = textwrap.dedent(m[1])
    if trial_file:
        with open(trial_file, encoding="utf-8") as f:
            trial = json.load(f)
        # a fixed last zoom: -zg guesses it from the data (10, 11 and 12 were seen), so two runs could not be compared
        script, z = re.subn(r"-zg\b", trial["maxzoom"], script)
        value = json.dumps(trial["filter"], separators=(",", ":")) if "filter" in trial else None
        script, n = re.subn(r"-j ('[^']*')", lambda m: f"{shlex.join(trial['options'])} -j " + (f"'{value}'" if value else m[1]), script)
        if n != 1 or z != 1 or "'" in (value or ""):
            sys.exit(f'weekly.yml: step "{name}" has {n} -j filters and {z} -zg, or there is a quote in {trial_file}')
    print(script)


def files(iso, build):
    import publish
    with open(f"{WORK}/{iso}-stats.json", encoding="utf-8") as f:
        stats = json.load(f)
    with open(f"{WORK}/stats-{build}.json", "w", encoding="utf-8") as f:
        json.dump({"schema_version": publish.SCHEMA_VERSION, "build": build, "countries": [stats], "continents": []}, f, ensure_ascii=False)
    publish.PMTILES = {k: v for k, v in publish.PMTILES.items() if os.path.exists(f"{WORK}/{v}-{build}.pmtiles")}
    publish.write_regions(WORK, build, [iso], f"regions-{build}.json")


def size(path):
    return os.path.getsize(path) if os.path.exists(path) else None


def load(path):
    if size(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except ValueError:  # its step was stopped while writing
            pass


def report(iso, build):
    steps = []
    if size(f"{OUT}/{iso}-steps.jsonl"):
        with open(f"{OUT}/{iso}-steps.jsonl", encoding="utf-8") as f:
            steps = [json.loads(line) for line in f]
    ok = {s["step"]: s["exit"] == 0 for s in steps}
    r = {"iso": iso, "build": build, "extract": load(f"{OUT}/{iso}-extract.json"), "steps": steps, "pmtiles": {}}
    stats, rels, regions = load(f"{WORK}/{iso}-stats.json"), load(f"{WORK}/{iso}-route-rels.json"), load(f"{WORK}/{iso}-regions.json")
    r["areas_counted"] = stats and stats["area_count"]
    r["routes"] = None if rels is None else len(rels)
    r["regions"] = None if regions is None else len(regions)
    r["regions_over_180"] = [x["code"] for x in regions or [] if x["bbox"][2] - x["bbox"][0] > 180]
    r["areas"] = r["areas_over_180"] = None
    if ok.get("region") and size(f"{WORK}/{iso}-features.geojsonseq"):  # a stopped step leaves only a part of the file
        boxes = []
        with open(f"{WORK}/{iso}-features.geojsonseq", encoding="utf-8") as f:
            for line in f:
                boxes.append([int(v) for v in json.loads(line)["properties"]["cover_box"].split(",")])
        r["areas"], r["areas_over_180"] = len(boxes), sum(x1 - x0 > 512 for x0, _, x1, _ in boxes)
    r["stats_bytes"], r["regions_bytes"] = size(f"{WORK}/stats-{build}.json"), size(f"{WORK}/regions-{build}.json")
    for name in ("protected-areas", "routes"):
        path = f"{WORK}/{name}-{build}.pmtiles"
        if size(path):
            try:
                tiles = [(n, "/".join(map(str, tile_stats.zxy(t)))) for t, _, n in tile_stats.tiles(path)]
                largest, strategies = max(tiles), tile_stats.pmtiles_metadata(path).get("strategies") or []
            except Exception as e:  # a file its step did not finish
                r["pmtiles"][name] = {"error": str(e)}
                continue
            r["pmtiles"][name] = {"bytes": size(path), "tiles": len(tiles), "largest_tile_bytes": largest[0], "largest_tile": largest[1],
                                  "features_or_detail_dropped": {f"z{z}": s for z, s in enumerate(strategies) if set(s) - {"tiny_polygons"}}}
    with open(f"{OUT}/{iso}.json", "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=1)

    def n(v):
        return "-" if v is None else f"{v:,}"
    pa, ro = (r["pmtiles"].get(k, {}) for k in ("protected-areas", "routes"))
    md = [f"## {iso}: extract {n((r['extract'] or {}).get('bytes'))} bytes, snapshot {(r['extract'] or {}).get('snapshot', '-')}", "",
          "| Step | Seconds | Result | Peak memory of a process, MiB | Lowest free memory, MiB | Lowest free disk, GiB |", "|---|---|---|---|---|---|"]
    for s in steps:
        md.append(f"| {s['step']} | {s['seconds']:,.0f} | {s['result']} | {n(s['peak_process_mib'])} | {n(s['lowest_free_memory_mib'])} | {s['lowest_free_disk_gib']} |")
        if "filter_seconds" in s:
            md.append(f"| - of it the filter ({n(s['filtered_bytes'])} bytes kept) | {s['filter_seconds']:,.0f} | | | | |")
    md += ["", "| What | Value |", "|---|---|", f"| Protected areas in the file / counted in the country | {n(r['areas'])} / {n(r['areas_counted'])} |",
           f"| Hiking routes | {n(r['routes'])} |", f"| Regions | {n(r['regions'])} |",
           f"| Stats / regions JSON, bytes | {n(r['stats_bytes'])} / {n(r['regions_bytes'])} |"]
    for label, t in (("Protected areas", pa), ("Routes", ro)):
        md += [f"| {label} PMTiles, bytes | {n(t.get('bytes'))} {t.get('error', '')} |",
               f"| - largest tile, bytes (limit 500,000) | {n(t.get('largest_tile_bytes'))} at {t.get('largest_tile', '-')} |",
               f"| - features or detail dropped | {json.dumps(t['features_or_detail_dropped']) if t.get('features_or_detail_dropped') else 'no' if t.get('bytes') else '-'} |"]
    md += [f"| Regions / areas over the 180th meridian (box around the whole world) | {', '.join(r['regions_over_180']) or 'none'} / {n(r['areas_over_180'])} |", "",
           ""]
    log = [f"{t:>8} s  {line}" for s in steps for t, line in s["log"] if re.search(r"::warning::|coastline ways|admin units|units missing|peak memory|routes with ways|segments|Error|no admin_level|with website|subdivision admin_level|country cover", line)]
    md += ["```", *(line[:300] for line in log), "```"]
    with open(f"{OUT}/{iso}.md", "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    print("\n".join(md))


# Nine countries of data-20261229-39 (run 52515822195), extracts of 2026-12-28; seconds = build_region.py with the sea cut (HR: 300 of 330 s)
NINE = {"bytes": 10_364_901_408, "areas": 23_870, "routes": 91_357, "regions": 367, "region_seconds": 2_097, "protected-areas": 28_621_691,
        "routes_file": 144_044_777, "stats_bytes": 245_482, "regions_bytes": 99_368}
# Sum of the continent extracts on download.geofabrik.de, 2026-12-28 (HEAD). They overlap a little; Russia may be in two (at most 5 %)
WORLD = 86_740_456_690


def estimate(*paths):
    """World = measured countries + rest of the world x (value per extract byte): all measured together, and the lowest and
    highest of the groups (the nine countries, each large country)."""
    groups = {"nine": NINE}
    for path in paths:
        r = load(path)
        if not r["extract"]:  # not downloaded: nothing measured
            continue
        reg = next((s for s in r["steps"] if s["step"] == "region" and s["exit"] == 0), {})
        groups[r["iso"]] = {"bytes": r["extract"]["bytes"], "areas": r["areas"], "routes": r["routes"], "regions": r["regions"],
                            "region_seconds": reg.get("seconds"), "stats_bytes": r["stats_bytes"], "regions_bytes": r["regions_bytes"],
                            "protected-areas": r["pmtiles"].get("protected-areas", {}).get("bytes"), "routes_file": r["pmtiles"].get("routes", {}).get("bytes")}
    print("| Value | " + " | ".join(groups) + " | World low | World middle | World high |\n" + "|---" * (len(groups) + 4) + "|")
    for key in NINE:
        row = [g[key] for g in groups.values()]
        if key == "bytes":
            low = mid = high = WORLD
        else:
            known = [(g[key], g["bytes"]) for g in groups.values() if g[key] is not None]
            total, size_ = sum(v for v, _ in known), sum(b for _, b in known)
            rates = [v / b for v, b in known]
            low, mid, high = (total + (WORLD - size_) * rate for rate in (min(rates), total / size_, max(rates)))
        print(f"| {key} | " + " | ".join("-" if v is None else f"{v:,.0f}" for v in row) + f" | {low:,.0f} | {mid:,.0f} | {high:,.0f} |")


if __name__ == "__main__":
    commands = {f.__name__: f for f in (step, weekly, files, report, estimate)}
    if len(sys.argv) < 3 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    sys.exit(commands[sys.argv[1]](*sys.argv[2:]))
