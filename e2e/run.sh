#!/usr/bin/env bash
# Usage: e2e/run.sh [install|good|bad]
# Needs the image canary-verdict:e2e on the nodes of the current cluster.
set -euo pipefail
cd "$(dirname "$0")/.."

ARGO=https://github.com/argoproj/argo-rollouts/releases/download/v1.11.0/install.yaml

cluster() { ${KUBECTL:-kubectl} "$@"; }
k() { cluster --namespace canary-verdict "$@"; }
image() { sed 's|IMAGE$|canary-verdict:e2e|; s|ghcr.io/kplaushku/canary-verdict/server:.*|canary-verdict:e2e|' "$1"; }
status() { k get rollout shop --output jsonpath="{.status.$1}"; }

install() {
  cluster create namespace argo-rollouts
  cluster --namespace argo-rollouts apply --server-side --filename "$ARGO" >/dev/null
  cluster create namespace canary-verdict
  k create configmap canary-verdict --from-file config.toml=/dev/stdin <e2e/config.toml
  k create configmap shop --from-file shop.py=/dev/stdin <e2e/shop.py
  k create configmap load --from-file load.py=/dev/stdin <e2e/load.py
  image deploy/canary-verdict.yaml | k apply --filename -
  k apply --filename - <e2e/prometheus.yaml
  k apply --filename - <deploy/analysis-templates.yaml
  cluster --namespace argo-rollouts rollout status deployment argo-rollouts --timeout 180s
  k rollout status deployment prometheus --timeout 180s
  k rollout status deployment canary-verdict --timeout 60s
  release v1 0.02
  settle Healthy 120
}

release() {
  echo "== release $1, fails $2 of its requests"
  image e2e/shop.yaml | sed "s/SHOP_VERSION/$1/; s/SHOP_FAILURE_RATE/$2/" | k apply --filename - >/dev/null
}

settle() {
  local generation observed phase
  for _ in $(seq "$2"); do
    read -r generation observed phase < <(k get rollout shop --output \
      jsonpath='{.metadata.generation} {.status.observedGeneration} {.status.phase}{"\n"}')
    [[ $generation == "$observed" && $phase == "$1" ]] && return
    sleep 1
  done
  echo "after $2 seconds the rollout is $phase and not $1: $(status message)" >&2
  exit 1
}

analyses() {
  k get analysisrun --selector "rollouts-pod-template-hash=$(status currentPodHash)" --output \
    jsonpath='{range .items[*]}{.metadata.labels.rollout-type}={.status.phase} {end}'
}

ask() {
  local question
  question=$(k get analysisrun --selector "rollouts-pod-template-hash=$(status currentPodHash)" --output \
    jsonpath='{range .items[0].spec.args[*]}{.name}={.value}&{end}')
  k exec deploy/canary-verdict -- wget -qO- "http://127.0.0.1:8080/verdict?${question%&}"
}

good() {
  local answer ended
  release v2 0.02
  settle Healthy 420
  answer=$(ask) ended=$(analyses)
  echo "$answer"
  [[ $answer == *'"verdict": "promote"'* && $ended == *Step=Successful* && $ended == *Background=Successful* &&
    $(status stableRS) == "$(status currentPodHash)" ]] || { echo "v2 was not promoted: $ended" >&2; exit 1; }
  echo "v2 was promoted"
}

bad() {
  local answer ended
  release v3 0.10
  settle Degraded 180
  answer=$(ask) ended=$(analyses)
  echo "$answer"
  [[ $answer == *'"verdict": "rollback"'* && $ended == *Failed* && $(status abort) == true &&
    $(status stableRS) != "$(status currentPodHash)" ]] || { echo "v3 was not aborted: $ended" >&2; exit 1; }
  echo "v3 was aborted: $(status message)"
}

case "${1:-all}" in
  all) install && good && bad ;;
  install | good | bad) "$1" ;;
  *) echo "usage: e2e/run.sh [install|good|bad]" >&2 && exit 2 ;;
esac
