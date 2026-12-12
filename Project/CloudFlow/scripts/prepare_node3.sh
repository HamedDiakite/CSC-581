#!/usr/bin/env bash
# Run ONCE on node3 before deploying: create the local PV directory owned by UID 10001.
set -euo pipefail
sudo mkdir -p /data/cloudflow
sudo chown 10001:10001 /data/cloudflow
ls -ld /data/cloudflow
