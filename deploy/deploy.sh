#!/usr/bin/env bash
# Deploy one image tag (a full git SHA) of Saskatoon.
# Called by CI over SSH (forced command, tag in SSH_ORIGINAL_COMMAND) or by hand: ./deploy.sh <sha>
set -euo pipefail

TAG="${SSH_ORIGINAL_COMMAND:-${1:-}}"
[[ "$TAG" =~ ^[0-9a-f]{40}$ ]] || { echo "usage: deploy.sh <git-sha>" >&2; exit 1; }

cd "$(dirname "$0")"
export IMAGE_TAG="$TAG"
manage() { docker compose run --rm --no-deps web python saskatoon/manage.py "$@"; }

docker compose pull web
manage check --deploy --fail-level ERROR
./backup.sh "pre-${TAG:0:7}"
manage migrate --noinput
docker compose up -d --no-deps --wait web

sed -i "s/^IMAGE_TAG=.*/IMAGE_TAG=$TAG/" .env
echo "$(date -Is) $TAG" >> deploys.log
docker image prune -af --filter "until=720h" >/dev/null
echo "deployed $TAG"
