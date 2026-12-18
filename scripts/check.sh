#!/bin/sh
set -eu
ROOT=$(CDPATH='' cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
test -n "${NEW_API_SOURCE:-}" || { echo "Set NEW_API_SOURCE to an unmodified New API v1.0.0-rc.53 checkout" >&2; exit 2; }
test "$(git -C "$NEW_API_SOURCE" rev-parse HEAD)" = 0143253591179419b6a1a374ee8e350018dd6c66
test -z "$(git -C "$NEW_API_SOURCE" status --porcelain)"
tmp=$(mktemp -d)
trap 'rm -f "$tmp/check"; rmdir "$tmp"' EXIT
(cd "$NEW_API_SOURCE" && go build -mod=readonly -o "$tmp/check" "$ROOT/tests/verify.go")
python3 tests/catalog_cases.py
"$tmp/check" lint plugin.js
"$tmp/check" routes plugin.js
for f in fixture catalog-fixture; do
  "$tmp/check" test plugin.js --fixture "tests/$f.json"
done
test -z "$(git -C "$NEW_API_SOURCE" status --porcelain)"
