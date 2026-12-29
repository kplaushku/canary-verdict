#!/usr/bin/env bash
# Runs e2e/run.sh on k3s in Docker.
set -euo pipefail
cd "$(dirname "$0")/.."

node=canary-verdict-k3s
docker build --tag canary-verdict:e2e .
trap 'docker rm --force --volumes "$node" >/dev/null' EXIT
docker run --detach --privileged --name "$node" --tmpfs /run --tmpfs /var/run rancher/k3s:v1.34.2-k3s1 \
  server --disable traefik --disable metrics-server --disable servicelb --disable local-storage
until docker exec "$node" kubectl wait node --all --for condition=Ready --timeout 60s 2>/dev/null; do sleep 1; done
docker save canary-verdict:e2e | docker exec --interactive "$node" ctr --namespace k8s.io images import -
KUBECTL="docker exec --interactive $node kubectl" e2e/run.sh "$@"
