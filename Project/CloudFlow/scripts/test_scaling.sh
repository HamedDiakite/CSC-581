#!/usr/bin/env bash
# Report test S1/S2: scale the inference tier 3 -> 5 -> 3 and record timings. Run on node1.
source "$(dirname "$0")/common.sh"
start_log test_scaling

DEPLOY=cloudflow-inference
log "S1 baseline"
k get deploy -l app=cloudflow
k get pods -l app=cloudflow -o wide

log "S2 scaling ${DEPLOY} to 5 replicas"
start=$(now_ms)
k scale "deploy/${DEPLOY}" --replicas=5
wait_rollout "${DEPLOY}" 300s
log "scale-up 3 -> 5 ready in $(( $(now_ms) - start )) ms"
k get pods -l tier=inference -o wide
k get endpoints cloudflow-inference-svc

log "scaling ${DEPLOY} back to 3 replicas"
start=$(now_ms)
k scale "deploy/${DEPLOY}" --replicas=3
until [[ "$(k get pods -l tier=inference --no-headers | wc -l)" -eq 3 ]]; do sleep 1; done
log "scale-down 5 -> 3 completed in $(( $(now_ms) - start )) ms"
k get pods -l tier=inference -o wide
k get rs -l tier=inference
