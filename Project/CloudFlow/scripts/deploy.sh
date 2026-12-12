#!/usr/bin/env bash
# Deploy CloudFlow in dependency order (storage -> deployments -> services). Run on node1.
#
# Usage (from Project/CloudFlow):  ./scripts/deploy.sh
source "$(dirname "$0")/common.sh"
start_log deploy
cd "${PROJECT_DIR}" || exit 1

log "cluster nodes"
k get nodes -o wide

if k get svc -A --no-headers | grep -v cloudflow-ingress-svc | grep -q ':30080/'; then
  log "WARNING: another Service already uses NodePort 30080:"
  k get svc -A | grep ':30080/'
  log "delete it (k delete svc <name> -n <ns>) and re-run."
  exit 1
fi

log "applying storage/ (StorageClass, PV, PVC)"
k apply -f storage/
log "applying deployments/"
k apply -f deployments/
log "applying services/"
k apply -f services/

for d in cloudflow-storage cloudflow-inference cloudflow-preprocessor; do
  log "waiting for ${d}"
  wait_rollout "${d}" 300s
done

log "final state"
k get deploy -l app=cloudflow
k get pods -l app=cloudflow -o wide
k get svc -l app=cloudflow
k get pv,pvc
k get endpoints -l app=cloudflow
