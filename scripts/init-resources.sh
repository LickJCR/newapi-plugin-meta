#!/bin/sh
# Linux Docker, Compose v2, run from a trusted checkout.
set -eu
umask 077
cd "$(dirname "$0")/../deploy/resources"
test "$(id -u)" -eq 0 || { echo 'Run as root to set the SQLite directory owner' >&2; exit 1; }
if [ -L data ] || [ -e data/meta.db ] || [ -e data/meta.db-wal ] || [ -e data/meta.db-shm ] || [ -e data/meta.db.binding-key ] || [ -L data/meta.db.binding-key ]; then
  echo 'Existing data or symlink detected. Preserve the entire data directory.' >&2
  exit 1
fi
install -d -m 0700 -o 65532 -g 65532 data
docker compose config -q
docker compose build meta-resources
docker compose run --rm --no-deps -T meta-resources init
