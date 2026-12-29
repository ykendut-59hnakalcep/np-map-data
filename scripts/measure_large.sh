#!/usr/bin/env bash
# Measures parks, statistics and hiking routes of one country with the weekly build's own scripts (measure-large.yml).
# Usage: measure_large.sh ISO GEOFABRIK_PATH SUBDIVISION_LEVEL (0 = lowest); env USER_AGENT, JOB_START (epoch s),
# AREA_FILTER (optional: file with the trial settings of tippecanoe for the areas, config/areas-low-zoom.json).
# No -e: a failed step is recorded and the later ones still run on what exists. Exit 1 when any step failed.
# An extract that is already in pbf/ is not downloaded (local test with the fixture).
set -uo pipefail
ISO=$1 PATH_=$2 LEVEL=$3 FAILED=0
export BUILD=measure-$ISO
PBF=pbf/$ISO.osm.pbf
mkdir -p work pbf measure
step() { python scripts/measure_large.py step "$ISO" "$@" || { FAILED=1; return 1; }; }
report() { python scripts/measure_large.py report "$ISO" "$BUILD"; }
# minute of the job a step may run until: 338 is the job's end, so the report and the upload always run

DATE=local
if [ ! -f "$PBF" ]; then
  echo "$ISO $PATH_" > "work/$ISO-region.txt"
  DATE=$(scripts/geofabrik_snapshot.sh "work/$ISO-region.txt") || { echo "no snapshot date" >&2; exit 1; }
  # as weekly.yml: a dated file, resumed when it is cut off
  step download 200 0 curl -fsSL --connect-timeout 60 --retry 5 --retry-delay 60 --retry-all-errors -C - -A "$USER_AGENT" \
    -o "$PBF" "https://download.geofabrik.de/$PATH_/${PATH_##*/}-$DATE.osm.pbf" || { report; exit 1; }
fi
printf '{"bytes": %s, "snapshot": "%s"}\n' "$(stat -c %s "$PBF")" "$DATE" > "measure/$ISO-extract.json"

ARGS=(--pbf "$PBF" --iso "$ISO" --out work --warn-units)   # numbers of an incomplete country are better than none
[ "$LEVEL" = 0 ] || ARGS+=(--subdivision-admin-level "$LEVEL")
step region 285 0 python scripts/build_region.py "${ARGS[@]}"
rm -f "$PBF" "work/$ISO-filtered.osm.pbf"   # disk
for NAME in "protected-areas" "routes"; do
  FILTER=()
  [ "$NAME" != protected-areas ] || [ -z "${AREA_FILTER:-}" ] || FILTER=("$AREA_FILTER")
  python scripts/measure_large.py weekly "Make $NAME PMTiles" "${FILTER[@]}" > "work/$NAME.sh" || FAILED=1
  step "$NAME" 315 0 bash -e "work/$NAME.sh"
done
step files 320 0 python scripts/measure_large.py files "$ISO" "$BUILD"
report
exit $FAILED
