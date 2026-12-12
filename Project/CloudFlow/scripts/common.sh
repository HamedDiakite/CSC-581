#!/usr/bin/env bash
# Shared helpers for CloudFlow scripts. Sourced, not executed.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
RESULTS_DIR="${PROJECT_DIR}/results"
NODEPORT_URL="${NODEPORT_URL:-http://127.0.0.1:30080}"
mkdir -p "${RESULTS_DIR}"

# kubectl wrapper: RKE2 does not put kubectl on PATH (same helper as report Appendix A).
RKE2_KUBECTL=/var/lib/rancher/rke2/bin/kubectl
RKE2_KUBECONFIG=/etc/rancher/rke2/rke2.yaml
k() {
  if [[ -x "${RKE2_KUBECTL}" ]]; then
    sudo env KUBECONFIG="${RKE2_KUBECONFIG}" "${RKE2_KUBECTL}" "$@"
  else
    kubectl "$@"
  fi
}

ts() { date '+%Y-%m-%d %H:%M:%S'; }
now_ms() { date +%s%3N; }
log() { echo "[$(ts)] $*"; }

# Start teeing all script output into results/<name>_<timestamp>.log
start_log() {
  local name="$1"
  LOG_FILE="${RESULTS_DIR}/${name}_$(date +%Y%m%d_%H%M%S).log"
  exec > >(tee -a "${LOG_FILE}") 2>&1
  log "CloudFlow ${name} - output saved to ${LOG_FILE}"
  log "host: $(hostname)"
}

# Create a small test JPEG if none is supplied (needs python3 + Pillow, or ImageMagick).
ensure_test_image() {
  local path="$1"
  [[ -f "${path}" ]] && return 0
  if python3 -c "import PIL" 2>/dev/null; then
    python3 -c "from PIL import Image; Image.new('RGB',(640,480),(200,40,40)).save('${path}','JPEG')"
  elif command -v convert >/dev/null; then
    convert -size 640x480 xc:'#c82828' "${path}"
  else
    echo "No test image at ${path}. Copy any JPEG there (e.g. scp from your Mac) and re-run." >&2
    exit 1
  fi
}

wait_rollout() { k rollout status "deploy/$1" --timeout="${2:-180s}"; }
