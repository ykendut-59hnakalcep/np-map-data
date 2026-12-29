#!/usr/bin/env bash
# Street files of all countries for weekly.yml: build_streets.sh REGIONS PBF_DIR OUT_DIR BUILD
# REGIONS: one country per line, ISO first. Streets are optional and must never cost the release (vault decision
# "2026-12-29 Street search files"): a failed country is a warning, only a finished, checked file reaches OUT_DIR, and
# publish.py keeps the previous entry of a country without one. So this always exits 0.
# Time: env JOB_START (epoch s). Nothing is built when the job is past START_MAX min; after BUDGET min no country goes on:
# 220 + 43 + ~60 min for rd5, manifest and upload stay under the job's 340.
set -uo pipefail
REGIONS=$1 PBF=$2 OUT=$3 BUILD=$4
START_MAX=220 BUDGET=43
NOW=$(date +%s)
if [ $((NOW - JOB_START)) -gt $((START_MAX * 60)) ]; then
  echo "::warning::street files skipped: the job is past minute $START_MAX, previous entries are kept"
  exit 0
fi
DEADLINE=$((NOW + BUDGET * 60))
TMP=$OUT/streets-tmp LOG=$OUT/streets.log
OK=0 ALL=0 BYTES=0 PEAK=0
printf '| Street file | Seconds | Bytes | Peak MiB | Result |\n|---|---|---|---|---|\n' > "$OUT/streets.md"
while read -r ISO _ || [ -n "$ISO" ]; do
  echo "::group::streets $ISO"
  START=$(date +%s) FILE=streets-$ISO-$BUILD.sqlite.gz SIZE=- RESULT=ok
  LEFT=$((DEADLINE - START))
  : > "$LOG"
  if [ "$LEFT" -lt 60 ]; then
    RESULT="not built: time budget"
  elif timeout -k 30 "$LEFT" python scripts/street_index.py "$PBF/$ISO.osm.pbf" "$ISO" "$TMP" "$BUILD" < /dev/null 2>&1 | tee "$LOG"; then
    if mv "$TMP/$FILE" "$OUT/"; then SIZE=$(stat -c %s "$OUT/$FILE"); else RESULT="failed (no file)"; fi
  else
    RESULT="failed (exit $?; 124 = time budget, 137 = killed)"
  fi
  rm -rf "$TMP"
  MIB=$(sed -n 's/.*peak memory \([0-9,]*\) MiB.*/\1/p' "$LOG" | tr -d ,)
  echo "::endgroup::"
  echo "| $ISO | $(($(date +%s) - START)) | $SIZE | ${MIB:--} | $RESULT |" | tee -a "$OUT/streets.md"
  ALL=$((ALL + 1))
  [ "${MIB:-0}" -gt "$PEAK" ] && PEAK=$MIB
  if [ "$RESULT" = ok ]; then OK=$((OK + 1)) BYTES=$((BYTES + SIZE)); else echo "::warning::street file $ISO: $RESULT"; fi
done < "$REGIONS"
echo "| all: $OK of $ALL | $(($(date +%s) - NOW)) | $BYTES | $PEAK | |" | tee -a "$OUT/streets.md"
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then cat "$OUT/streets.md" >> "$GITHUB_STEP_SUMMARY"; fi
exit 0
