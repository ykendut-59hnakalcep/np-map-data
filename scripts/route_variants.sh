#!/usr/bin/env bash
# Measurement only, never published: builds the routes PMTiles with several tippecanoe flag sets from ONE
# route_segments.py output and prints tile_stats.py (file size, tiles, total/avg/p95/max per zoom) for each.
# Run by weekly.yml in a dry run with route_variants=true, and by test.yml on the fixture.
# Usage: route_variants.sh ROUTES.geojsonseq OUT_DIR   (env TIPPECANOE: tippecanoe binary, default ~/tippecanoe/tippecanoe)
set -euo pipefail
IN=$1 OUT=$2
TC=${TIPPECANOE:-$HOME/tippecanoe/tippecanoe}
HERE=$(dirname "$0")
mkdir -p "$OUT"

# The app reads ref only in the label layer (minzoom 11) and osm_ids nowhere yet (route identify later, from z12).
ATTR='{"routes":["all",["attribute-filter","ref",[">=","$zoom",11]],["attribute-filter","osm_ids",[">=","$zoom",12]]]}'
REF='{"routes":["attribute-filter","ref",[">=","$zoom",11]]}'

variant() {  # NAME INPUT TIPPECANOE-FLAGS...
  local name=$1 in=$2 start=$SECONDS
  shift 2
  "$TC" -q -o "$OUT/$name.pmtiles" -l routes --drop-smallest-as-needed --force "$@" "$in"
  echo "== $name: $((SECONDS - start)) s, flags: $*"
  python "$HERE/tile_stats.py" "$OUT/$name.pmtiles"
}

# One feature per segment instead of per segment and colour (the rejected "c0..cN" design, measured for size only):
# consecutive features with the same geometry and zoom range are one slot set of route_segments.py.
python - "$IN" "$OUT/one-line.geojsonseq" <<'PY'
import json, sys
RANK = {"iwn": 4, "nwn": 3, "rwn": 2, "lwn": 1}
n_in = n_out = 0
def write(group, out):
    ps = [g["properties"] for g in group]
    # Not exactly one slot set (e.g. two single-colour segments with the same geometry): write them one by one.
    if len(group) > 1 and not (len(group) == ps[0].get("slots", 1) and [p.get("slot", 0) for p in ps] == list(range(len(group)))):
        return sum(write([g], out) for g in group)
    props = {"colors": ",".join(p.get("osmc_color", "") for p in ps),
             "networks": ",".join(p.get("network", "") for p in ps),
             "osm_ids": ",".join(p["osm_ids"] for p in ps)}
    net = max((p.get("network", "") for p in ps), key=lambda n: RANK.get(n, 0))
    refs = sorted({r for p in ps for r in p.get("ref", "").split("; ") if r})
    props.update({k: v for k, v in (("network", net), ("ref", "; ".join(refs))) if v})
    feat = {"type": "Feature", "properties": props, "geometry": group[0]["geometry"]}
    if "tippecanoe" in group[0]:
        feat["tippecanoe"] = group[0]["tippecanoe"]
    out.write(json.dumps(feat, ensure_ascii=False) + "\n")
    return 1
with open(sys.argv[1], encoding="utf-8") as f, open(sys.argv[2], "w", encoding="utf-8") as out:
    group = []
    for line in f:
        feat = json.loads(line)
        n_in += 1
        if group and (feat["geometry"] != group[0]["geometry"] or feat.get("tippecanoe") != group[0].get("tippecanoe")):
            n_out += write(group, out); group = []
        group.append(feat)
    if group:
        n_out += write(group, out)
assert n_out > 0 or n_in == 0
print(f"one-line: {n_in} features -> {n_out}", file=sys.stderr)
PY

variant base-z14        "$IN" -Z8 -z14                      # current weekly.yml flags
variant z14-attr        "$IN" -Z8 -z14 -j "$ATTR"
variant z13             "$IN" -Z8 -z13                      # overzoom from z13, half the z14 precision
variant z13d13          "$IN" -Z8 -z13 -d13                 # overzoom from z13, same grid as z14 -d12
variant z13d13-attr     "$IN" -Z8 -z13 -d13 -j "$ATTR"
variant z13d13-noids    "$IN" -Z8 -z13 -d13 -x osm_ids -j "$REF"
variant z13d13-attr-S2  "$IN" -Z8 -z13 -d13 -j "$ATTR" -S2 --simplification-at-maximum-zoom=1
variant z13d13-attr-S4  "$IN" -Z8 -z13 -d13 -j "$ATTR" -S4 --simplification-at-maximum-zoom=1
variant one-line-z13d13-attr "$OUT/one-line.geojsonseq" -Z8 -z13 -d13 -j "$ATTR"
ls -l "$OUT"
