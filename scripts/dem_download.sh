#!/usr/bin/env bash
# Downloads the Copernicus GLO-30 COG tiles named in <tiles.txt> (scripts/dem_tiles.py output, e.g. N47E019) into
# <out-dir>/<name>.tif. Tiles not in the bucket's tileList.txt (sea, unreleased) are skipped with a message.
# usage: scripts/dem_download.sh <tiles.txt> <out-dir>    (needs curl; $USER_AGENT optional)
# Used by build_rd5.sh (rd5 routing data), the terrain step of weekly.yml (same folder, so each tile is fetched once)
# and the terrain raster dry run.
set -euo pipefail
TILES=$1
OUT=$2
DEM_URL=https://copernicus-dem-30m.s3.amazonaws.com   # GLO-30 Public, AWS open data (registry.opendata.aws/copernicus-dem)
CURL=(curl -fsSL --connect-timeout 60 --retry 5 --retry-delay 60 --retry-all-errors -A "${USER_AGENT:-np-map-data-pipeline/1}")
mkdir -p "$OUT"
"${CURL[@]}" "$DEM_URL/tileList.txt" | tr -d '\r' > "$OUT/tileList.txt"   # CRLF line ends
while read -r t; do
  name="Copernicus_DSM_COG_10_${t:0:3}_00_${t:3}_00_DEM"
  if grep -qx "$name" "$OUT/tileList.txt"; then
    # a tile already here is complete (weekly.yml: the terrain step downloads them before build_rd5.sh): .part until then
    [ -s "$OUT/$t.tif" ] && continue
    "${CURL[@]}" -C - -o "$OUT/$t.tif.part" "$DEM_URL/$name/$name.tif"
    mv "$OUT/$t.tif.part" "$OUT/$t.tif"
  else
    echo "no GLO-30 tile $name: no elevation there" >&2
  fi
done < "$TILES"
ls "$OUT"/*.tif > /dev/null || { echo "no GLO-30 tile found" >&2; exit 1; }
