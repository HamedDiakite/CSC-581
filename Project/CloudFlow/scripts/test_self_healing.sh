#!/usr/bin/env bash
# Report test S3/S3a/S4: delete one inference pod, measure time until a replacement is READY,
# and send an upload during recovery. Run on node1.
source "$(dirname "$0")/common.sh"
start_log test_self_healing

IMG="${1:-/tmp/cloudflow-test.jpg}"
ensure_test_image "${IMG}"
DESIRED=$(k get deploy cloudflow-inference -o jsonpath='{.spec.replicas}')

log "before"
k get pods -l tier=inference -o wide
VICTIM=$(k get pods -l tier=inference -o jsonpath='{.items[0].metadata.name}')

log "S3 deleting ${VICTIM}"
start=$(now_ms)
k delete pod "${VICTIM}" --wait=false

log "S4 upload during recovery"
curl -sS -w '\nHTTP %{http_code}\n' -F "file=@${IMG};type=image/jpeg" "${NODEPORT_URL}/upload" || true

until [[ "$(k get deploy cloudflow-inference -o jsonpath='{.status.readyReplicas}')" == "${DESIRED}" ]] \
      && ! k get pod "${VICTIM}" >/dev/null 2>&1; do
  sleep 1
done
log "S3a recovered to ${DESIRED}/${DESIRED} ready in $(( $(now_ms) - start )) ms"

log "after (note the new pod name)"
k get pods -l tier=inference -o wide
k get rs -l tier=inference
k get events --sort-by=.lastTimestamp | grep -i inference | tail -n 10 || true
