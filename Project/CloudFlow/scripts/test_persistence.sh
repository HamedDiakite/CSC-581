#!/usr/bin/env bash
# Report tests P1-P4: write through the pipeline, delete the storage pod, verify the data survives.
# Run on node1.
source "$(dirname "$0")/common.sh"
start_log test_persistence

IMG="${1:-/tmp/cloudflow-test.jpg}"
ensure_test_image "${IMG}"
sp() { k get pods -l tier=storage -o jsonpath='{.items[0].metadata.name}'; }

log "P1 PV/PVC binding and placement"
k get pv,pvc
k get pods -l tier=storage -o wide

log "P2 upload through the pipeline"
RESP=$(curl -sS -F "file=@${IMG};type=image/jpeg" "${NODEPORT_URL}/upload")
echo "${RESP}"
RECORD_ID=$(echo "${RESP}" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("record_id") or "")')
[[ -n "${RECORD_ID}" ]] || { log "FAIL: upload did not return a record_id"; exit 1; }
OLD_POD=$(sp)
log "record ${RECORD_ID} stored by ${OLD_POD}; files on the PV:"
k exec "${OLD_POD}" -- ls -l /data/cloudflow /data/cloudflow/images | tail -n 5

log "P3 deleting storage pod ${OLD_POD}"
start=$(now_ms)
k delete pod "${OLD_POD}"
until NEW_POD=$(sp 2>/dev/null) && [[ -n "${NEW_POD}" && "${NEW_POD}" != "${OLD_POD}" ]] \
      && [[ "$(k get pod "${NEW_POD}" -o jsonpath='{.status.containerStatuses[0].ready}')" == "true" ]]; do
  sleep 1
done
log "replacement ${NEW_POD} ready in $(( $(now_ms) - start )) ms"
k get pods -l tier=storage -o wide

log "P4 data survival: record ${RECORD_ID} read back through the new pod"
k exec "${NEW_POD}" -- ls -l /data/cloudflow/images/"${RECORD_ID}".png
k exec "${NEW_POD}" -- python -c "import json,urllib.request; print(json.load(urllib.request.urlopen('http://localhost:8000/records/${RECORD_ID}')))"
log "P4 new upload after recovery"
curl -sS -w '\nHTTP %{http_code}\n' -F "file=@${IMG};type=image/jpeg" "${NODEPORT_URL}/upload"
log "PASS if the record above was returned by ${NEW_POD} and the new upload has stored=true"
