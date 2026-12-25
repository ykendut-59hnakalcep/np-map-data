#!/usr/bin/env bash
# Test routes on the built rd5 files and scripts/check_rd5.py; used by rd5-dry-run.yml and weekly.yml.
#
# usage: scripts/check_rd5_routes.sh <brouter-source-dir> <work-dir of build_rd5.sh> <countries> <expected rd5 names>
#   <countries>: comma-separated iso codes that were built; a test route runs only when all its countries are built
#   <expected rd5 names>: comma-separated, "" = only check that there is at least one valid file
# Output: <work-dir>/check.md (rd5 table, test routes, JVM time and memory per route); fails when a check fails.
set -euo pipefail

HERE=$(dirname "$(realpath "$0")")   # before the cd: $0 may be relative
SRC=$(realpath "$1")
cd "$2"
COUNTRIES=$3
EXPECTED=$4
JAR=$(ls "$SRC"/brouter-server/build/libs/brouter-*-all.jar)
# Test routes, trekking profile: name|countries needed|from lon,lat|to lon,lat|min filtered ascent (m)
# Budapest (Batthyany ter, ~105 m) -> Dobogoko (~700 m) needs elevation; Vienna -> Bratislava crosses the AT-SK border
TEST_ROUTES="budapest-dobogoko|HU|19.0389,47.5068|18.8975,47.7190|300
vienna-bratislava|AT,SK|16.3738,48.2082|17.1077,48.1486|0"

ROUTES=()
: > time-routes.md
while IFS='|' read -r NAME NEEDS FROM TO MIN; do
  for c in ${NEEDS//,/ }; do [[ ",$COUNTRIES," == *",$c,"* ]] || continue 2; done
  /usr/bin/time -v -o "time-$NAME.txt" java -Xmx1g -cp "$JAR" btools.server.BRouter tmp/segments "$SRC/misc/profiles2" 0 trekking "$FROM|$TO" < /dev/null
  mv testtrack0.gpx "$NAME.gpx"
  ROUTES+=("$NAME.gpx" "$MIN")
  grep -E "Elapsed|Maximum resident" "time-$NAME.txt" | sed "s/^\s*/- route $NAME (whole JVM run): /" >> time-routes.md
done <<< "$TEST_ROUTES"
# tee: the table is in the log even when the check fails (pipefail fails the script then)
python "$HERE/check_rd5.py" tmp/segments "$SRC/misc/profiles2/lookups.dat" bef "$EXPECTED" "${ROUTES[@]}" | tee check.md
tee -a check.md < time-routes.md
