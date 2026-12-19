#!/bin/sh
# Run on the Linux Docker host from a checkout. Never copy or print the DB URL.
set -eu
umask 077
root=$(CDPATH='' cd "$(dirname "$0")/.." && pwd)
: "${PG_CONTAINER:?Set PG_CONTAINER to the existing PostgreSQL container}"
: "${PG_ADMIN:?Set PG_ADMIN to its database owner}"
: "${PG_DATABASE:?Set PG_DATABASE to the New API database}"
: "${PG_HOST:?Set PG_HOST to the PostgreSQL service on the application network}"
case "$PG_DATABASE" in *[!A-Za-z0-9_-]*) echo 'Use a simple database name' >&2; exit 1;; esac
case "$PG_HOST" in *[!A-Za-z0-9_.-]*) echo 'Set a DNS name without scheme or port' >&2; exit 1;; esac
test "$(id -u)" -eq 0 || { echo 'Run as root on the Docker host for secret file ownership' >&2; exit 1; }
run_psql() {
 docker exec -i "$PG_CONTAINER" psql -X -v ON_ERROR_STOP=1 -U "$PG_ADMIN" -d "$PG_DATABASE" "$@"
}
dir="$root/deploy/resources/secrets"
mkdir -p "$dir"
chmod 700 "$dir"
count=$(run_psql -Atc "SELECT count(*) FROM pg_roles WHERE rolname='meta_resources_app'")
if [ "$count" = 1 ] && [ ! -s "$dir/database" ]; then
 echo 'Role already exists. Restore the matching secrets/database first.' >&2
 exit 1
fi
if [ "$count" = 0 ] && [ -e "$dir/database" ]; then
 echo 'Existing secret without matching role. Check the target database.' >&2
 exit 1
fi
run_psql < "$root/resources/schema.sql"
if [ "$count" = 0 ]; then
 password=$(openssl rand -hex 32)
 printf 'postgres://meta_resources_app:%s@%s:5432/%s?sslmode=disable\n' "$password" "$PG_HOST" "$PG_DATABASE" >"$dir/database"
 chown 65532:65532 "$dir/database"
 chmod 0400 "$dir/database"
 printf '%s\n%s\n' "$password" "$password" | run_psql -c '\password meta_resources_app'
 unset password
fi
echo 'Meta Resources schema ready. Store secrets/database securely outside Git.'
