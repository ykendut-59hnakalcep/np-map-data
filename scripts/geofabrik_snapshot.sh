#!/usr/bin/env bash
# Prints the newest Geofabrik snapshot date (YYMMDD) whose dated extract exists for every region.
# Usage: geofabrik_snapshot.sh REGIONS_FILE   (column 2 = Geofabrik path, e.g. europe/hungary); needs $USER_AGENT.
# Exit 1: no date found; exit 3: the server cannot be reached from here (start the job again: it gets another runner).
# Geofabrik publishes the daily files country by country through the night, so the countries' -latest dates can differ
# (2026-12-26 00:30 UTC: hungary-261225, slovakia-261224, germany-261224 -> the build hit a 404). Dated files stay for
# several days, so: start at the oldest -latest date, check every region's dated file, and step a day back if one is
# missing. Big extracts (germany) redirect to an undated mirror, so only the check covers them.
set -euo pipefail
WAITS=${GEOFABRIK_WAITS:-60 120 240}   # seconds between the tries

# Headers of URL to stdout. 0 = found, 1 = the server says there is no such file (404), 3 = no usable answer: a failed
# connection or a busy server is not "no file" (2026-12-29: two runners could not connect and reported missing dates)
head_() {
  local out code wait
  for wait in $WAITS end; do
    out=$(curl -sSI --connect-timeout 60 --max-time 120 -A "$USER_AGENT" -w '\n%{http_code}' "$1") || true
    code=${out##*$'\n'}
    case "$code" in
      2??|3??) printf '%s\n' "$out"; return 0 ;;
      404) return 1 ;;
    esac
    echo "no answer for $1 (HTTP ${code:-000}), next: $wait" >&2   # seconds to wait, or end
    [ "$wait" = end ] || sleep "$wait"
  done
  return 3
}
unreachable() {
  echo "::error::download.geofabrik.de cannot be reached from this machine (or it is overloaded); this says nothing about the files. Start the job again later." >&2
  exit 3
}

mapfile -t PATHS < <(awk '{print $2}' "$1")
DATE=""
for P in "${PATHS[@]}"; do
  RC=0
  H=$(head_ "https://download.geofabrik.de/$P/${P##*/}-latest.osm.pbf") || RC=$?
  [ "$RC" != 3 ] || unreachable
  [ "$RC" = 0 ] || { echo "::error::Geofabrik has no extract $P" >&2; exit 1; }
  D=$(tr -d '\r' <<< "$H" | awk 'tolower($1) == "location:" {print $2}' | grep -oE -- '-[0-9]{6}\.osm\.pbf$' | tr -dc 0-9 || true)
  if [ ${#D} -eq 6 ] && { [ -z "$DATE" ] || [ "$D" -lt "$DATE" ]; }; then DATE=$D; fi
done
[ -n "$DATE" ] || DATE=$(date -u +%y%m%d)
for _ in 1 2 3 4 5; do
  MISSING=""
  for P in "${PATHS[@]}"; do
    RC=0
    head_ "https://download.geofabrik.de/$P/${P##*/}-$DATE.osm.pbf" > /dev/null || RC=$?
    [ "$RC" != 3 ] || unreachable
    [ "$RC" = 0 ] || { MISSING=$P; break; }
  done
  [ -z "$MISSING" ] && { echo "$DATE"; exit 0; }
  echo "$MISSING has no $DATE file, trying the day before" >&2
  DATE=$(date -u -d "20$DATE -1 day" +%y%m%d)
done
echo "no snapshot date found that every region has" >&2
exit 1
