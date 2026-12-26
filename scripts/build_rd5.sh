#!/usr/bin/env bash
# Builds BRouter rd5 routing files from one or more OSM extracts, with Copernicus GLO-30 elevation (1 arcsecond).
#
# usage: scripts/build_rd5.sh <brouter-source-dir> <work-dir> <extract.osm.pbf>...
#   <brouter-source-dir>: BRouter checkout at the pinned tag, with `./gradlew :brouter-server:fatJar` already run
#   Several extracts (neighbouring countries) are merged with osmium-tool first: BRouter's cutter reads one PBF, and
#   ways that cross a border must be in that one input for the rd5 cells at the border to link both sides.
#   needs: java 17+, python with requirements.txt (pyosmium), curl, GNU time (/usr/bin/time), osmium-tool (several
#   extracts only), GDAL tools on PATH or behind the command prefix in $GDAL (e.g. "docker run --rm -v <work>:<work> ...").
#   DELETE_EXTRACTS=1 deletes the extracts once they are merged (runner disk); otherwise they are kept.
#   RD5_EXPECTED=<comma-separated rd5 names> (rd5_expected of config/regions.json): every other square is a stub too,
#   also one with a .bef (E5_N55-E20_N55 lie in Germany's bbox but hold only Danish/Swedish ferry and buffer pieces).
#   Unset or empty = only squares without a .bef are stubs.
# Output: <work-dir>/tmp/segments/*.rd5 (5x5 degree files with 1" elevation; stubs without a .bef for their square or
# not in RD5_EXPECTED in <work-dir>/stubs/), <work-dir>/measure.md (seconds, peak memory, free disk per
# step; sizes). Inputs and intermediate files are deleted as soon as the next step no longer needs them.
# Same inputs give the same routing data; the rd5 files differ only in their creation timestamp (WayLinker).
set -euo pipefail

SRC=$(realpath "$1")
WORK=$(realpath -m "$2")
shift 2
PBFS=()
for p in "$@"; do PBFS+=("$(realpath "$p")"); done
[ ${#PBFS[@]} -gt 0 ] || { echo "no extract given" >&2; exit 2; }
HERE=$(dirname "$(realpath "$0")")
JAR=$(ls "$SRC"/brouter-server/build/libs/brouter-*-all.jar)
PROFILES="$SRC/misc/profiles2"
GDAL=${GDAL:-}
UA=${USER_AGENT:-np-map-data-pipeline/1}
DEM_URL=https://copernicus-dem-30m.s3.amazonaws.com   # GLO-30 Public, AWS open data (registry.opendata.aws/copernicus-dem)
CURL=(curl -fsSL --connect-timeout 60 --retry 5 --retry-delay 60 --retry-all-errors -A "$UA")
# The planet script's heap (misc/scripts/mapcreation/process_pbf_planet.sh) without -Xms, so peak RSS shows real use.
JAVA=(java -Xmx6144M -Xmn256M -cp "$JAR")

mkdir -p "$WORK"/cog "$WORK"/hgt "$WORK"/bef
rm -rf "$WORK/tmp" && mkdir -p "$WORK"/tmp/{nodetiles,waytiles,waytiles55,nodes55,unodes55,segments}
MEASURE="$WORK/measure.md"
SIZES="$WORK/sizes.md"
printf '| Step | Seconds | Peak RSS (MB) | Free disk after (GB) |\n|---|---|---|---|\n' > "$MEASURE"
printf '\n| Data | Files | Bytes |\n|---|---|---|\n' > "$SIZES"

free_gb() { df -BG --output=avail "$WORK" | tail -1 | tr -dc 0-9; }
size_row() {  # size_row <label> <files...>: one row of the size table, written before the files are deleted
  local label=$1
  shift
  echo "| $label | $# | $(cat "$@" | wc -c) |" >> "$SIZES"
}

measure() {  # measure <step> <command...>: wall time and peak resident memory of one process (GNU time)
  local step=$1
  shift
  /usr/bin/time -v -o "$WORK/time-$step.txt" "$@"
  awk -F': ' -v step="$step" -v disk="$(free_gb)" '
    /Elapsed \(wall clock\)/ { n = split($2, a, ":"); s = 0; for (i = 1; i <= n; i++) s = s * 60 + a[i] }
    /Maximum resident set size/ { rss = $2 / 1024 }
    END { printf "| %s | %.0f | %.0f | %s |\n", step, s, rss, disk }' "$WORK/time-$step.txt" >> "$MEASURE"
}

timed() {  # timed <step> <command...>: wall time only (shell loops and docker runs)
  local step=$1 start=$SECONDS
  shift
  "$@"
  echo "| $step | $((SECONDS - start)) | not measured | $(free_gb) |" >> "$MEASURE"
}

dem_download() {  # GLO-30 COG tiles over each extract's bbox; tiles not in tileList.txt (sea, unreleased) stay missing
  # tileList.txt has CRLF line ends
  "${CURL[@]}" "$DEM_URL/tileList.txt" | tr -d '\r' > "$WORK/cog/tileList.txt"
  local t name
  while read -r t; do
    name="Copernicus_DSM_COG_10_${t:0:3}_00_${t:3}_00_DEM"
    if grep -qx "$name" "$WORK/cog/tileList.txt"; then
      "${CURL[@]}" -C - -o "$WORK/cog/$t.tif" "$DEM_URL/$name/$name.tif"
    else
      echo "no GLO-30 tile $name: no elevation there" >&2
    fi
  done < "$WORK/dem-tiles.txt"
  ls "$WORK"/cog/*.tif > /dev/null || { echo "no GLO-30 tile found for the extracts" >&2; return 1; }
}

dem_hgt() {  # COG mosaic -> one 3601x3601 Int16 .hgt per tile, pixel centres on whole arcseconds (BRouter's 1" grid)
  $GDAL gdalbuildvrt -q "$WORK/cog/all.vrt" "$WORK"/cog/*.tif
  local t lat lon
  while read -r t; do
    [ -f "$WORK/cog/$t.tif" ] || continue
    lat=$((10#${t:1:2})); [ "${t:0:1}" = S ] && lat=$((-lat))
    lon=$((10#${t:4:3})); [ "${t:3:1}" = W ] && lon=$((-lon))
    # GLO-30 pixel centres are already on this grid below 50 deg; bilinear only resamples the narrower columns further north
    # shellcheck disable=SC2046
    $GDAL gdalwarp -q -overwrite -r bilinear -ot Int16 -dstnodata -32768 -ts 3601 3601 \
      -te $(awk -v x="$lon" -v y="$lat" 'BEGIN { h = 0.5 / 3600; printf "%.10f %.10f %.10f %.10f", x - h, y - h, x + 1 + h, y + 1 + h }') \
      "$WORK/cog/all.vrt" "$WORK/hgt/$t.tif"
    $GDAL gdal_translate -q -of SRTMHGT "$WORK/hgt/$t.tif" "$WORK/hgt/$t.hgt"
    rm "$WORK/hgt/$t.tif"
  done < "$WORK/dem-tiles.txt"
}

# 1-degree DEM tiles: union over the extracts' header bboxes (fewer tiles than one bbox around all of them)
python "$HERE/dem_tiles.py" "${PBFS[@]}" > "$WORK/dem-tiles.txt"
size_row "OSM extracts" "${PBFS[@]}"
if [ ${#PBFS[@]} -eq 1 ]; then
  PBF=${PBFS[0]}
else
  # osmium merge needs all inputs from the same point in time (no history file): same replication timestamp
  : > "$WORK/timestamps.txt"
  for p in "${PBFS[@]}"; do
    ts=$(osmium fileinfo -g header.option.osmosis_replication_timestamp "$p")
    [ -n "$ts" ] || { echo "$p: no replication timestamp in the header" >&2; exit 1; }
    echo "$ts $(basename "$p")" >> "$WORK/timestamps.txt"
  done
  cat "$WORK/timestamps.txt"
  [ "$(cut -d' ' -f1 "$WORK/timestamps.txt" | sort -u | wc -l)" -eq 1 ] || { echo "extracts are from different times" >&2; exit 1; }
  PBF="$WORK/merged.osm.pbf"
  measure merge osmium merge --no-progress -O -o "$PBF" "${PBFS[@]}"
  if [ "${DELETE_EXTRACTS:-0}" = 1 ]; then rm "${PBFS[@]}"; fi
  size_row "merged PBF (osmium merge)" "$PBF"
fi

timed dem-download dem_download
size_row "GLO-30 COG tiles" "$WORK"/cog/*.tif
timed dem-hgt dem_hgt
rm -f "$WORK"/cog/*.tif "$WORK/cog/all.vrt"
size_row ".hgt tiles" "$WORK"/hgt/*.hgt
# 5x5 degree .bef rasters (srtm_<lon>_<lat>.bef, 1"), only where .hgt tiles exist
measure dem-bef "${JAVA[@]}" btools.mapcreator.ElevationRasterTileConverter all "$WORK/hgt" "$WORK/bef" 1
rm -f "$WORK"/hgt/*.hgt
size_row ".bef rasters ($(cd "$WORK/bef" && ls | tr '\n' ' '))" "$WORK"/bef/*.bef

# Map creation as in process_pbf_planet.sh: cut, unify positions + elevation, link ways into rd5
cd "$WORK/tmp"
# avoidMapPolling: without it OsmParser waits ~2 min for the PBF to grow (the planet script downloads while cutting).
# useDenseMaps (as the planet script): node maps sized by the id range, not by the node count. The default
# TinyDenseLongMap stores 8+ bytes per node, which grows past the heap with many countries.
measure cut "${JAVA[@]}" -Ddeletetmpfiles=true -DavoidMapPolling=true -DuseDenseMaps=true btools.mapcreator.OsmFastCutter \
  "$PROFILES/lookups.dat" nodetiles waytiles nodes55 waytiles55 bordernids.dat relations.dat restrictions.dat \
  "$PROFILES/all.brf" "$PROFILES/trekking.brf" "$PROFILES/softaccess.brf" "$PBF"
if [ "$PBF" = "$WORK/merged.osm.pbf" ]; then rm "$PBF"; fi
measure unify "${JAVA[@]}" -Ddeletetmpfiles=true btools.mapcreator.PosUnifier \
  nodes55 unodes55 bordernids.dat bordernodes.dat "$WORK/bef"
measure link "${JAVA[@]}" -DskipEncodingCheck=true btools.mapcreator.WayLinker \
  unodes55 waytiles55 bordernodes.dat restrictions.dat "$PROFILES/lookups.dat" "$PROFILES/all.brf" segments rd5
# Stubs (squares without a .bef, elevation type 3, or not in RD5_EXPECTED: ferry and buffer fragments outside the
# countries) go to stubs/, so segments/ holds only the files weekly.yml publishes (check_rd5.stubs)
mkdir -p "$WORK/stubs" && rm -f "$WORK"/stubs/*.rd5
python "$HERE/check_rd5.py" --stubs "$WORK/tmp/segments" "$WORK/bef" "${RD5_EXPECTED:-}" | while read -r n; do
  if [ -n "$n" ]; then mv "$WORK/tmp/segments/$n" "$WORK/stubs/"; fi
done
ls "$WORK"/tmp/segments/*.rd5 > /dev/null   # at least one released file left
size_row "rd5 ($(cd "$WORK/tmp/segments" && ls | tr '\n' ' '))" "$WORK"/tmp/segments/*.rd5
if compgen -G "$WORK/stubs/*.rd5" > /dev/null; then
  size_row "rd5 stubs, not published ($(cd "$WORK/stubs" && ls | tr '\n' ' '))" "$WORK"/stubs/*.rd5
fi
cat "$SIZES" >> "$MEASURE"
