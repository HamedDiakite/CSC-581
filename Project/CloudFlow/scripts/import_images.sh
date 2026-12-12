#!/usr/bin/env bash
# Import the CloudFlow image tarball into RKE2's containerd (k8s.io namespace, where kubelet looks).
# Run on EVERY node: node1, node2 and node3.
#
# Usage:  ./scripts/import_images.sh [~/cloudflow-images.tar]
source "$(dirname "$0")/common.sh"
start_log "import_images_$(hostname)"

TAR="${1:-$HOME/cloudflow-images.tar}"
CTR=/var/lib/rancher/rke2/bin/ctr
SOCK=/run/k3s/containerd/containerd.sock
[[ -f "${TAR}" ]] || { log "tarball not found: ${TAR}"; exit 1; }

sudo "${CTR}" -a "${SOCK}" -n k8s.io images import "${TAR}"
log "images now in containerd on $(hostname):"
sudo "${CTR}" -a "${SOCK}" -n k8s.io images ls | grep cloudflow
