#!/usr/bin/env bash
# Trial build of the world outside the nine weekly countries (trial-europe.yml): the weekly build's own scripts, nothing is released.
# Usage: trial_europe.sh countries "ISO ISO ..." OUT.tar.xz   parks, routes, stats, regions of the countries of one job; env
#                                                             DATE (YYMMDD), USER_AGENT, JOB_START
#        trial_europe.sh merge "ISO ISO ..." IN.tar.xz ...    the shared files and the tables; env JOB_START
# No -e: a country or step that fails is recorded and left out, the others go on. An extract already in pbf/ is not
# downloaded (local test).
set -uo pipefail
mkdir -p work pbf measure
MODE=$1 ISOS=$2; shift 2
step() { python scripts/measure_large.py step "$@"; }
drop() { for f in work/"$1"-*; do [ ! -e "$f" ] || rm -- "$f"; done; }   # a failed country leaves no half-written file

get() {   # ISO PATH: one dated file, resumed when it is cut off (as weekly.yml)
  local file=pbf/${2##*/}.osm.pbf
  [ -f "$file" ] && return 0
  step "$1" "download-${2##*/}" 200 0 curl -fsSL --connect-timeout 60 --retry 5 --retry-delay 60 --retry-all-errors -C - -A "$USER_AGENT" \
    -o "$file" "https://download.geofabrik.de/$2/${2##*/}-$DATE.osm.pbf"
}

if [ "$MODE" = countries ]; then
  # some runners never reach the server: fail at once, "re-run failed jobs" takes another runner (not for a local test)
  [ -n "$(ls pbf)" ] || curl -fsSI --connect-timeout 60 --retry 3 --retry-delay 30 --retry-all-errors -A "$USER_AGENT" -o /dev/null https://download.geofabrik.de/ || exit 1
  python scripts/trial_europe.py files "$ISOS" > work/files.txt || exit 1
  while read -r PATH_ EXTRA COUNTRIES; do
    FIRST=${COUNTRIES%%:*} PBF=pbf/${PATH_##*/}.osm.pbf
    get "$FIRST" "$PATH_" || { rm -f "$PBF"; continue; }
    for E in $([ "$EXTRA" = - ] || tr , ' ' <<< "$EXTRA"); do
      if get "$FIRST" "$E" && step "$FIRST" "concat-${E##*/}" 290 0 python scripts/trial_europe.py concat pbf/joined.osm.pbf "$PBF" "pbf/${E##*/}.osm.pbf"; then
        mv pbf/joined.osm.pbf "$PBF"
      else
        echo "::warning::$FIRST: built without $E"
      fi
      rm -f "pbf/${E##*/}.osm.pbf"
    done
    WHOLE=""   # the first country built from the file keeps all its areas and routes, the others only their own areas
    for C in $COUNTRIES; do
      ISO=${C%%:*} LEVEL=${C##*:}
      ARGS=(--pbf "$PBF" --iso "$ISO" --out work --warn-units --close-gaps 300 --boundary --regions work/regions-trial.json)
      [ "$LEVEL" = 0 ] || ARGS+=(--subdivision-admin-level "$LEVEL")
      step "$ISO" region 300 0 python scripts/build_region.py "${ARGS[@]}" < /dev/null || { echo "::warning::$ISO failed, left out"; drop "$ISO"; continue; }
      if [ -z "$WHOLE" ]; then
        WHOLE=$ISO
      else
        python scripts/trial_europe.py own "$ISO"
        rm -f work/"$ISO"-route-*
      fi
    done
    rm -f "$PBF"   # disk
  done < work/files.txt
  # only what the merge reads; xz: the parts of all jobs together are the largest storage of the trial
  find work measure -name '*-features.geojsonseq' -o -name '*-route-ways.geojsonseq' -o -name '*-route-rels.json' \
    -o -name '??-stats.json' -o -name '??-regions.json' -o -name '??-boundary.wkb' -o -name '*-steps.jsonl' | sort > parts.txt
  XZ_OPT="-6 -T0" tar -cJf "$1" -T parts.txt && ls -l "$1"
else
  for PART in "$@"; do tar -xJf "$PART" || echo "::warning::$PART cannot be read"; done
  FAILED=0
  for V in released low-zoom; do   # the same areas with today's settings and with the proposed ones
    BUILD=trial; [ "$V" = low-zoom ] || BUILD=released
    python scripts/measure_large.py weekly "Make protected-areas PMTiles" "config/areas-$V.json" > "work/$V.sh" || exit 1
    # "released" may fail: it does when tiles pass the limit, which is one of the questions
    BUILD=$BUILD step EU "areas-$V" 300 0 bash -e "work/$V.sh" || [ "$V" = released ] || FAILED=1
  done
  python scripts/measure_large.py weekly "Make routes PMTiles" > work/routes.sh || exit 1
  BUILD=trial step EU routes 320 0 bash -e work/routes.sh || FAILED=1
  step EU overlaps 325 0 python scripts/trial_europe.py overlaps || FAILED=1
  step EU publish 325 0 python scripts/trial_europe.py publish || FAILED=1
  python scripts/trial_europe.py table "$ISOS" || FAILED=1
  exit $FAILED
fi
