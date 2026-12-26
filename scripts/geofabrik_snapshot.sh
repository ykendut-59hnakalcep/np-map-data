#!/usr/bin/env bash
# Prints the newest Geofabrik snapshot date (YYMMDD) whose dated extract exists for every region.
# Usage: geofabrik_snapshot.sh REGIONS_FILE   (column 2 = Geofabrik path, e.g. europe/hungary); needs $USER_AGENT.
# Geofabrik publishes the daily files country by country through the night, so the countries' -latest dates can differ
# (2026-12-26 00:30 UTC: hungary-261225, slovakia-261224, germany-261224 -> the build hit a 404). Dated files stay for
# several days, so: start at the oldest -latest date, check every region's dated file, and step a day back if one is
# missing. Big extracts (germany) redirect to an undated mirror, so only the check covers them.
set -euo pipefail
CURL=(curl -fsSI --connect-timeout 60 --retry 5 --retry-delay 60 --retry-all-errors -A "$USER_AGENT")
mapfile -t PATHS < <(awk '{print $2}' "$1")
DATE=""
for P in "${PATHS[@]}"; do
  D=$("${CURL[@]}" "https://download.geofabrik.de/$P/${P##*/}-latest.osm.pbf" \
    | tr -d '\r' | awk 'tolower($1) == "location:" {print $2}' | grep -oE -- '-[0-9]{6}\.osm\.pbf$' | tr -dc 0-9 || true)
  if [ ${#D} -eq 6 ] && { [ -z "$DATE" ] || [ "$D" -lt "$DATE" ]; }; then DATE=$D; fi
done
[ -n "$DATE" ] || DATE=$(date -u +%y%m%d)
for _ in 1 2 3 4 5; do
  MISSING=""
  for P in "${PATHS[@]}"; do
    # no --retry here: a 404 is the answer, not a network error
    curl -fsI -o /dev/null --connect-timeout 60 -A "$USER_AGENT" "https://download.geofabrik.de/$P/${P##*/}-$DATE.osm.pbf" \
      || { MISSING=$P; break; }
  done
  [ -z "$MISSING" ] && { echo "$DATE"; exit 0; }
  echo "$MISSING has no $DATE file, trying the day before" >&2
  DATE=$(date -u -d "20$DATE -1 day" +%y%m%d)
done
echo "no snapshot date found that every region has" >&2
exit 1
