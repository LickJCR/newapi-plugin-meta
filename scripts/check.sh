#!/bin/sh
set -eu
ROOT=$(CDPATH='' cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
test -n "${NEW_API_SOURCE:-}" || { echo "Set NEW_API_SOURCE to a clean New API rc.47 or rc.53 checkout" >&2; exit 2; }
case "$(git -C "$NEW_API_SOURCE" rev-parse HEAD)" in
  e835b1bfc43b565d625537830dbfb19328925134) EXPECT_META_MODE=video ;;
  0143253591179419b6a1a374ee8e350018dd6c66) EXPECT_META_MODE=provider ;;
  *) echo "Expected the stock v1.0.0-rc.47 or v1.0.0-rc.53 commit" >&2; exit 2 ;;
esac
export EXPECT_META_MODE
test -z "$(git -C "$NEW_API_SOURCE" status --porcelain)"
tmp=$(mktemp -d)
trap 'rm -f "$tmp/check" "$tmp/usage.json" "$tmp/https.json" "$tmp/site.js" "$tmp/site.json"; rmdir "$tmp"' EXIT
(cd "$NEW_API_SOURCE" && go build -mod=readonly -o "$tmp/check" "$ROOT/tests/verify.go")
python3 tests/catalog_cases.py
unset EXPECT_META_VERSION
"$tmp/check" lint plugin.js
"$tmp/check" routes plugin.js
"$tmp/check" test plugin.js --fixture tests/fixture.json
python3 tests/usage_cases.py > "$tmp/usage.json"
"$tmp/check" test plugin.js --fixture "$tmp/usage.json"
python3 tests/https_cases.py > "$tmp/https.json"
"$tmp/check" test plugin.js --fixture "$tmp/https.json"
if [ "$EXPECT_META_MODE" = provider ]; then
  "$tmp/check" test plugin.js --fixture tests/catalog-fixture.json
fi
python3 -B scripts/configure_downloads.py gateway.example.com meta-api.example.com -o "$tmp/site.js"
python3 -B tests/https_cases.py gateway.example.com meta-api.example.com > "$tmp/site.json"
EXPECT_META_VERSION='2.1.1+site.562f50ed7ae8' "$tmp/check" routes "$tmp/site.js"
"$tmp/check" lint "$tmp/site.js"
"$tmp/check" test "$tmp/site.js" --fixture tests/fixture.json
"$tmp/check" test "$tmp/site.js" --fixture "$tmp/usage.json"
"$tmp/check" test "$tmp/site.js" --fixture "$tmp/site.json"
if [ "$EXPECT_META_MODE" = provider ]; then
  "$tmp/check" test "$tmp/site.js" --fixture tests/catalog-fixture.json
fi
test -z "$(git -C "$NEW_API_SOURCE" status --porcelain)"
