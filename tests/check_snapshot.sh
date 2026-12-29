#!/usr/bin/env bash
# geofabrik_snapshot.sh with a fake curl: MODE ok | missing | down | flaky
set -euo pipefail
FAKE=$(mktemp -d); trap 'rm -rf "$FAKE"' EXIT
cat > "$FAKE/curl" <<'EOF'
#!/usr/bin/env bash
URL=$(printf '%s\n' "$@" | grep ^https); echo "$URL" >> "$FAKE/calls"
case "$MODE" in
  down) echo "curl: (7) Failed to connect" >&2; printf '\n000'; exit 7 ;;
  flaky) [ "$(wc -l < "$FAKE/calls")" -gt 2 ] || { printf '\n000'; exit 7; } ;;
esac
case "$URL" in
  *-latest.osm.pbf) printf 'HTTP/1.1 307 x\r\nLocation: %s\r\n\n307' "${URL/latest/261228}" ;;
  *b-261228.osm.pbf) if [ "$MODE" = missing ]; then printf 'HTTP/1.1 404 x\r\n\n404'; else printf 'HTTP/1.1 200 OK\r\n\n200'; fi ;;
  *) printf 'HTTP/1.1 200 OK\r\n\n200' ;;
esac
EOF
chmod +x "$FAKE/curl"; printf 'AA x/a 0\nBB x/b 0\n' > "$FAKE/r"
export FAKE USER_AGENT=test GEOFABRIK_WAITS="0 0"
run() { : > "$FAKE/calls"; RC=0; OUT=$(MODE=$1 PATH="$FAKE:$PATH" bash scripts/geofabrik_snapshot.sh "$FAKE/r" 2> "$FAKE/err") || RC=$?; }
run ok;      [ "$RC $OUT" = "0 261228" ]
run missing; [ "$RC $OUT" = "0 261227" ] && grep -q "x/b has no 261228 file" "$FAKE/err"
run flaky;   [ "$RC $OUT" = "0 261228" ]
run down;    [ "$RC" = 3 ] && [ -z "$OUT" ] && [ "$(wc -l < "$FAKE/calls")" = 3 ] && grep -q "cannot be reached" "$FAKE/err" && ! grep -q "has no" "$FAKE/err"
echo "snapshot ok"
