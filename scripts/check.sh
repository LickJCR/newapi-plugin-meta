#!/bin/sh
set -eu
ROOT=$(CDPATH='' cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
test -n "${NEW_API_SOURCE:-}" || { echo "Set NEW_API_SOURCE to a clean New API checkout" >&2; exit 2; }
case "$(git -C "$NEW_API_SOURCE" rev-parse HEAD)" in
  2906e4f779b715f282ae11203211dca77051d5af) mode=video ;; # rc.38
  9978ee1e25a647bfe004e96c8719a2cb62c24732) mode=video ;; # rc.39
  0aec08fee811ec6136828fda790551b49e410301) mode=video ;; # rc.40
  2035a82aeb5414253a728bd937d4b8f97aa99b9b) mode=video ;; # rc.41
  6370b29424168039e94d40d610191e7d2e65dbf4) mode=images ;; # rc.42
  c6741c36a9a1a729554ad94ee99f21602a214a23) mode=images ;; # rc.43
  633b4c5b190dc1af99a2814391354d86948e7943) mode=images ;; # rc.44
  6cf0d90b5ff27f901697dddd61e0c28aba8efefc) mode=images ;; # rc.45
  7d8b91268dab69d7150f345c448b5e250163146a) mode=images ;; # rc.46
  e835b1bfc43b565d625537830dbfb19328925134) mode=images ;; # rc.47
  706144769e5bed5a47b78721e3bb11da3cf4c0b9) mode=images ;; # rc.48
  48a6c87f9e7757fdc58e5be9bcb4f8281ad0dfd0) mode=images ;; # rc.49
  f2aa91232ed3e5878a614762ace6736a2b74257f) mode=provider ;; # rc.50
  c9c6da2786b6a0912215127e78e28fbc6650c85f) mode=provider ;; # rc.51
  04dfcbb7128982d78b63a2ecb15f6d20c7305f44) mode=provider ;; # rc.52
  0143253591179419b6a1a374ee8e350018dd6c66) mode=provider ;; # rc.53
  *) echo "Expected stock v1.0.0-rc.38 through rc.53" >&2; exit 2 ;;
esac
test -z "$(git -C "$NEW_API_SOURCE" status --porcelain)"
tmp=$(mktemp -d)
trap 'rm -f "$tmp/check" "$tmp/usage.json" "$tmp/https.json" "$tmp/images.json" "$tmp/relay-images.json" "$tmp/without.js"; rmdir "$tmp"' EXIT
(cd "$NEW_API_SOURCE" && go build -mod=readonly -o "$tmp/check" "$ROOT/tests/verify.go")
python3 -B tests/catalog_cases.py
python3 -B tests/usage_cases.py > "$tmp/usage.json"
python3 -B tests/https_cases.py > "$tmp/https.json"
python3 -B tests/image_cases.py > "$tmp/images.json"
unset EXPECT_META_VERSION
"$tmp/check" lint plugin.js
EXPECT_META_MODE="$mode" "$tmp/check" routes plugin.js
for suite in tests/fixture.json "$tmp/usage.json" "$tmp/https.json"; do
  "$tmp/check" test plugin.js --fixture "$suite"
done
if [ "$mode" = provider ]; then
  "$tmp/check" test plugin.js --fixture tests/catalog-fixture.json
  python3 -B tests/image_cases.py --relay > "$tmp/relay-images.json"
  "$tmp/check" test plugin.js --fixture "$tmp/relay-images.json"
elif [ "$mode" = images ]; then
  "$tmp/check" test plugin.js --fixture "$tmp/images.json"
fi
if [ "$mode" = provider ]; then
  for missing in attachments paramOverride both; do
    echo "Testing the main upload without $missing"
    python3 -B tests/image_gateway.py mask "$missing" > "$tmp/without.js"
    EXPECT_META_MODE=provider "$tmp/check" routes "$tmp/without.js"
    "$tmp/check" test "$tmp/without.js" --fixture tests/catalog-fixture.json
    "$tmp/check" test "$tmp/without.js" --fixture "$tmp/relay-images.json"
  done
fi
test -z "$(git -C "$NEW_API_SOURCE" status --porcelain)"
