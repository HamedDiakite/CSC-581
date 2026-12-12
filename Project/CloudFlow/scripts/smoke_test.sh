#!/usr/bin/env bash
# End-to-end request through NodePort 30080 plus the sidecar /metrics check (report S4/S5). Run on node1.
#
# Usage:  ./scripts/smoke_test.sh [image.jpg]
source "$(dirname "$0")/common.sh"
start_log smoke_test

IMG="${1:-/tmp/cloudflow-test.jpg}"
ensure_test_image "${IMG}"

log "POST ${NODEPORT_URL}/upload"
curl -sS -w '\nHTTP %{http_code} in %{time_total}s\n' -F "file=@${IMG};type=image/jpeg" "${NODEPORT_URL}/upload"

log "GET ${NODEPORT_URL}/results?limit=3"
curl -sS "${NODEPORT_URL}/results?limit=3"; echo

POD=$(k get pods -l tier=inference -o jsonpath='{.items[0].metadata.name}')
log "sidecar metrics from ${POD}"
k exec "${POD}" -c metrics-collector -- curl -s localhost:9090/metrics | grep -E '^cloudflow_' || true
