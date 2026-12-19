#!/bin/sh
# Bootstrap a disposable private QA environment on a Linux Docker host.
set -eu
umask 077
cd "$(dirname "$0")/.."
test "$(uname -s)" = Linux
command -v docker >/dev/null
command -v openssl >/dev/null
python3 -c 'import requests'
export COMPOSE_PROJECT_NAME=newapi-meta-qa
test -z "$(docker ps -aq --filter label=com.docker.compose.project=newapi-meta-qa)"
test -z "$(docker volume ls -q | grep '^newapi-meta-qa_' || true)"
test -z "$(docker network ls -q --filter name=newapi-meta-qa_default)"
for f in .env qa.json cert.pem key.pem docker-compose.yml state-meta data logs;do
 if test -e "$f" || test -L "$f";then echo "Use a fresh copy of the tests, found $f" >&2;exit 1;fi
done
mkdir state-meta
cp tests/docker-compose.yml .
if [ "${1:-main}" = rc47 ]; then
  sed -i 's|calciumion/new-api:v1.0.0-rc.53@sha256:[0-9a-f]*|calciumion/new-api:v1.0.0-rc.47@sha256:938fa2713d4946723c9e9ce3076351c33f7770699fec92d23f3a26fd95791026|' docker-compose.yml
fi
for k in DB_PASSWORD REDIS_PASSWORD SESSION_SECRET CRYPTO_SECRET;do echo "$k=$(openssl rand -hex 20)";done >.env
echo COMPOSE_PROJECT_NAME=newapi-meta-qa >>.env
openssl req -x509 -nodes -newkey rsa:2048 -days 2 -keyout key.pem -out cert.pem -subj '/CN=api.meta.ai' -addext 'subjectAltName=DNS:api.meta.ai' 2>/dev/null
chmod 644 cert.pem
docker compose up -d
python3 -u tests/qa.py
if [ "${1:-main}" = rc47 ]; then
 python3 -u tests/rc47.py
 python3 -u tests/integration.py
 python3 -u tests/usage_e2e.py
 python3 -u tests/https_e2e.py
elif [ "${1:-main}" = pricing ]; then
 python3 -u tests/prices.py
elif [ "${1:-main}" = upgrade ]; then
 python3 -u tests/upgrade.py
 python3 -u tests/endpoints.py
 python3 -u tests/legacy.py
else
 python3 -u tests/catalog_e2e.py
 python3 -u tests/voice_boundary.py
 python3 -u tests/integration.py
 python3 -u tests/usage_e2e.py
 python3 -u tests/https_e2e.py
fi
