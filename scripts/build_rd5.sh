#!/usr/bin/env bash
# Builds BRouter rd5 routing files from one OSM extract, with Copernicus GLO-30 elevation (1 arcsecond).
#
# usage: scripts/build_rd5.sh <extract.osm.pbf> <brouter-source-dir> <work-dir>
#   <brouter-source-dir>: BRouter checkout at the pinned tag, with `./gradlew :brouter-server:fatJar` already run
#   needs: java 17+, python with requirements.txt (pyosmium), curl, GNU time (/usr/bin/time), GDAL tools on PATH or
#   behind the command prefix in $GDAL (e.g. "docker run --rm -v <work>:<work> ghcr.io/osgeo/gdal:...").
# Output: <work-dir>/tmp/segments/*.rd5 (5x5 degree files), <work-dir>/measure.md (seconds and peak memory per step).
# Same inputs give the same routing data; the rd5 files differ only in their creation timestamp (WayLinker).
set -euo pipefail

PBF=$(realpath "$1")
SRC=$(realpath "$2")
WORK=$(realpath -m "$3")
HERE=$(dirname "$(realpath "$0")")
JAR=$(ls "$SRC"/brouter-server/build/libs/brouter-*-all.jar)
PROFILES="$SRC/misc/profiles2"
GDAL=${GDAL:-}
UA=${USER_AGENT:-np-map-data-pipeline/1}
DEM_URL=https://copernicus-dem-30m.s3.amazonaws.com   # GLO-30 Public, AWS open data (registry.opendata.aws/copernicus-dem)
# The planet script's heap (misc/scripts/mapcreation/process_pbf_planet.sh) without -Xms, so peak RSS shows real use.
# No -DuseDenseMaps: that is for the planet; the default TinyDenseLongMap is made for extracts (fewer, sparse ids).
JAVA=(java -Xmx6144M -Xmn256M -cp "$JAR")

mkdir -p "$WORK"/cog "$WORK"/hgt "$WORK"/bef
rm -rf "$WORK/tmp" && mkdir -p "$WORK"/tmp/{nodetiles,waytiles,waytiles55,nodes55,unodes55,segments}
MEASURE="$WORK/measure.md"
printf '| Step | Seconds | Peak RSS (MB) |\n|---|---|---|\n' > "$MEASURE"

measure() {  # measure <step> <command...>: wall time and peak resident memory of one process (GNU time)
  local step=$1
  shift
  /usr/bin/time -v -o "$WORK/time-$step.txt" "$@"
  awk -F': ' -v step="$step" '
    /Elapsed \(wall clock\)/ { n = split($2, a, ":"); s = 0; for (i = 1; i <= n; i++) s = s * 60 + a[i] }
    /Maximum resident set size/ { rss = $2 / 1024 }
    END { printf "| %s | %.0f | %.0f |\n", step, s, rss }' "$WORK/time-$step.txt" >> "$MEASURE"
}

timed() {  # timed <step> <command...>: wall time only (shell loops and docker runs)
  local step=$1 start=$SECONDS
  shift
  "$@"
  echo "| $step | $((SECONDS - start)) | not measured |" >> "$MEASURE"
}

dem_download() {  # GLO-30 COG tiles over the extract's bbox; tiles not in tileList.txt (sea, unreleased) stay missing
  # tileList.txt has CRLF line ends
  curl -fsSL --retry 5 --retry-delay 60 --retry-all-errors -A "$UA" "$DEM_URL/tileList.txt" | tr -d '\r' > "$WORK/cog/tileList.txt"
  python "$HERE/dem_tiles.py" "$PBF" > "$WORK/dem-tiles.txt"
  local t name
  while read -r t; do
    name="Copernicus_DSM_COG_10_${t:0:3}_00_${t:3}_00_DEM"
    if grep -qx "$name" "$WORK/cog/tileList.txt"; then
      curl -fsSL --retry 5 --retry-delay 60 --retry-all-errors -C - -A "$UA" -o "$WORK/cog/$t.tif" "$DEM_URL/$name/$name.tif"
    else
      echo "no GLO-30 tile $name: no elevation there" >&2
    fi
  done < "$WORK/dem-tiles.txt"
  ls "$WORK"/cog/*.tif > /dev/null || { echo "no GLO-30 tile found for the extract" >&2; return 1; }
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

timed dem-download dem_download
timed dem-hgt dem_hgt
# 5x5 degree .bef rasters (srtm_<lon>_<lat>.bef, 1"), only where .hgt tiles exist
measure dem-bef "${JAVA[@]}" btools.mapcreator.ElevationRasterTileConverter all "$WORK/hgt" "$WORK/bef" 1

# Map creation as in process_pbf_planet.sh: cut, unify positions + elevation, link ways into rd5
cd "$WORK/tmp"
# avoidMapPolling: without it OsmParser waits ~2 min for the PBF to grow (the planet script downloads while cutting)
measure cut "${JAVA[@]}" -Ddeletetmpfiles=true -DavoidMapPolling=true btools.mapcreator.OsmFastCutter "$PROFILES/lookups.dat" \
  nodetiles waytiles nodes55 waytiles55 bordernids.dat relations.dat restrictions.dat \
  "$PROFILES/all.brf" "$PROFILES/trekking.brf" "$PROFILES/softaccess.brf" "$PBF"
measure unify "${JAVA[@]}" -Ddeletetmpfiles=true btools.mapcreator.PosUnifier \
  nodes55 unodes55 bordernids.dat bordernodes.dat "$WORK/bef"
measure link "${JAVA[@]}" -DskipEncodingCheck=true btools.mapcreator.WayLinker \
  unodes55 waytiles55 bordernodes.dat restrictions.dat "$PROFILES/lookups.dat" "$PROFILES/all.brf" segments rd5

{
  echo
  echo "| Data | Files | Bytes |"
  echo "|---|---|---|"
  echo "| OSM extract | 1 | $(stat -c %s "$PBF") |"
  echo "| GLO-30 COG tiles | $(ls "$WORK"/cog/*.tif | wc -l) | $(cat "$WORK"/cog/*.tif | wc -c) |"
  echo "| .hgt tiles | $(ls "$WORK"/hgt/*.hgt | wc -l) | $(cat "$WORK"/hgt/*.hgt | wc -c) |"
  echo "| .bef rasters ($(cd "$WORK/bef" && ls | tr '\n' ' ')) | $(ls "$WORK"/bef/*.bef | wc -l) | $(cat "$WORK"/bef/*.bef | wc -c) |"
  echo "| rd5 ($(cd "$WORK/tmp/segments" && ls | tr '\n' ' ')) | $(ls "$WORK"/tmp/segments/*.rd5 | wc -l) | $(cat "$WORK"/tmp/segments/*.rd5 | wc -c) |"
} >> "$MEASURE"
