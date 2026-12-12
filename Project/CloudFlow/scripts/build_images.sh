#!/usr/bin/env bash
# Build all four CloudFlow images on a FABRIC node (Runbook Step 5, normally node2) and save
# them into one tarball. Then run scripts/import_images.sh on EVERY node (node1, node2, node3).
#
# Usage (from Project/CloudFlow):  ./scripts/build_images.sh [output.tar]
source "$(dirname "$0")/common.sh"
start_log build_images

OUT="${1:-$HOME/cloudflow-images.tar}"
cd "${PROJECT_DIR}" || exit 1

if ! command -v docker >/dev/null; then
  log "docker not found. RKE2 nodes ship without Docker. Install it with:"
  log "  sudo apt-get update && sudo apt-get install -y docker.io"
  exit 1
fi

IMAGES=(
  "cloudflow-ingress:local Dockerfile"
  "cloudflow-inference:local Dockerfile.inference"
  "cloudflow-metrics:local Dockerfile.metrics"
  "cloudflow-storage:local Dockerfile.storage"
)
TAGS=()
for entry in "${IMAGES[@]}"; do
  read -r tag dockerfile <<<"${entry}"
  log "building ${tag} from ${dockerfile}"
  start=$(now_ms)
  sudo docker build -t "${tag}" -f "${dockerfile}" .
  log "built ${tag} in $(( ($(now_ms) - start) / 1000 ))s"
  TAGS+=("${tag}")
done

sudo docker images | grep -E '^cloudflow-' || true
log "saving images to ${OUT}"
sudo docker save -o "${OUT}" "${TAGS[@]}"
sudo chown "$(id -u):$(id -g)" "${OUT}"
ls -lh "${OUT}"

log "next: copy the tarball to node1 and node3, then run on ALL three nodes:"
log "  scp ${OUT} ubuntu@192.168.1.1:~/ && scp ${OUT} ubuntu@192.168.1.3:~/"
log "  ./scripts/import_images.sh ~/cloudflow-images.tar"
