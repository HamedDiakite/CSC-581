# CloudFlow: a cloud-native image inference pipeline on Kubernetes (FABRIC)

**Hamed Diakite** · CSC 581 Cloud Engineering · West Chester University · Fall 2026

CloudFlow turns a single-process image classifier into a three-tier, horizontally scalable
pipeline on a 3-node RKE2 Kubernetes cluster running on the FABRIC testbed. Users upload an
image; a preprocessing tier validates and normalizes it; a replicated inference tier classifies
it with MobileNetV2; and a storage tier persists the image and prediction on a PersistentVolume
that survives pod failures.

- Final technical report: [`../CSC581 - Final Technical Report.pdf`](../CSC581%20-%20Final%20Technical%20Report.pdf)
- Deliverable 1 (proposal): [`../CSC581 - Project Deliverable 1.pdf`](../CSC581%20-%20Project%20Deliverable%201.pdf)
- Step-by-step FABRIC runbook: [`docs/FABRIC_RUNBOOK.md`](docs/FABRIC_RUNBOOK.md)

> **Status (December 2026):** all code, Dockerfiles, manifests and scripts are complete and were
> checked locally (unit/integration tests, manifest schema validation; see *Verification*).
> **The pipeline has not yet been deployed on FABRIC.** Scaling, self-healing and persistence
> results are captured by the scripts into [`results/`](results/) when the deployment is run.

## Architecture and data flow

```mermaid
flowchart TD
    C["Client on laptop<br/>curl / browser -> 127.0.0.1:5555"] -->|"SSH tunnel -L 5555:127.0.0.1:30080"| N["node1 :30080"]
    N --> SVC1["cloudflow-ingress-svc<br/>NodePort 30080 -> 8080"]
    SVC1 --> P1["preprocessor pod A"] & P2["preprocessor pod B"]
    P1 & P2 -->|"POST /classify"| SVC2["cloudflow-inference-svc<br/>ClusterIP :5000"]
    SVC2 --> I1 & I2 & I3
    subgraph I1["inference pod 1"]
      C1["classifier :5000<br/>stats 127.0.0.1:8080"] -.localhost.- M1["metrics-collector :9090"]
    end
    subgraph I2["inference pod 2"]
      C2["classifier"] -.- M2["metrics-collector"]
    end
    subgraph I3["inference pod 3"]
      C3["classifier"] -.- M3["metrics-collector"]
    end
    I1 & I2 & I3 -->|"POST /records"| SVC3["cloudflow-storage-svc<br/>ClusterIP :8000"]
    SVC3 --> S["storage pod (node3)<br/>FastAPI + SQLite + image files"]
    S --> PV[("PVC -> local PV<br/>/data/cloudflow on node3")]
```

Plain-text version:

```
laptop :5555 ==SSH tunnel==> node1:30080
  -> cloudflow-ingress-svc (NodePort 30080 -> 8080)
     -> cloudflow-preprocessor x2   validate MIME, strip metadata, resize to 224x224
        -> cloudflow-inference-svc (ClusterIP 5000)
           -> cloudflow-inference x3  [classifier :5000 | metrics-collector :9090]
              -> cloudflow-storage-svc (ClusterIP 8000)
                 -> cloudflow-storage x1 (node3) -> PVC -> local PV /data/cloudflow
  <- JSON {label, confidence, model, inference_pod, record_id, stored, total_ms}
```

### Request lifecycle
1. `POST /upload` (multipart, field `file`) arrives at NodePort 30080; kube-proxy picks one of the two preprocessor pods.
2. The **preprocessor** rejects unsupported MIME types (415), empty/oversized/corrupt files (400/413), re-encodes the image as RGB (dropping EXIF metadata) and resizes it to 224x224 with OpenCV.
3. It calls `http://cloudflow-inference-svc:5000/classify`. The **classifier** applies ImageNet normalization, runs MobileNetV2 in ONNX Runtime and records latency in its in-process stats.
4. The classifier sends the image and prediction to `http://cloudflow-storage-svc:8000/records`. The **storage** service writes `images/<id>.png` and a row in `cloudflow.db` (SQLite) under `/data/cloudflow`.
5. The JSON result, including the stored `record_id`, returns along the same path. If storage is down, the prediction is still returned with `"stored": false` and a `storage_error`.

### Classifier model
The inference image uses a **pretrained MobileNetV2 (ONNX model zoo `mobilenetv2-12.onnx`) on
ONNX Runtime, CPU only** (no PyTorch, which keeps about 1.5 GB out of the image). The model and
ImageNet labels are downloaded during `docker build`, or taken from `models/` if you place them
there. If neither is possible (an IPv6-only build node without the files), the service starts in a
**deterministic fallback** mode that classifies by dominant colour. Every response and `/readyz`
reports which one is active (`"model": "mobilenetv2-onnx"` or `"deterministic-fallback"`), so a
demo can never silently pass off the fallback as the real model.

## Pod grouping and the sidecar choice

| Deployment | Containers per pod | Replicas | State | Placement | Image(s) |
|---|---|---|---|---|---|
| `cloudflow-preprocessor` | 1 (`preprocessor`) | 2 | stateless | any node | `cloudflow-ingress:local` |
| `cloudflow-inference` | 2 (`classifier` + `metrics-collector`) | 3 | stateless | any node | `cloudflow-inference:local`, `cloudflow-metrics:local` |
| `cloudflow-storage` | 1 (`storage`) | 1 | stateful (PVC) | node3 only, `Recreate` | `cloudflow-storage:local` |

Containers share a pod only when they must share a lifecycle and network namespace. Preprocessing
(cost depends on the upload size) and inference (near-constant cost) are separate Deployments so each
scales on its own and a change to one does not force a rebuild of the other.

The **metrics-collector sidecar** lives in every inference pod. The classifier exposes JSON stats on
`127.0.0.1:8080/stats`, reachable only from inside the pod. On each scrape of `:9090/metrics` the sidecar
reads those stats over the shared loopback and exports Prometheus metrics:
`cloudflow_inference_requests_total`, `cloudflow_inference_errors_total`,
`cloudflow_storage_failures_total`, `cloudflow_inference_latency_ms` (histogram),
`cloudflow_inference_last_latency_ms`, `cloudflow_classifier_up` and its own overhead
`cloudflow_sidecar_poll_ms`. A sidecar gives one collector per replica automatically (scale to 5
and you get 5 collectors), per-replica visibility, and keeps telemetry code out of the model image.

**Hardening:** every container runs as UID/GID 10001 (set in the Dockerfile and in
`securityContext`), `runAsNonRoot`, `allowPrivilegeEscalation: false`, all capabilities dropped.
Main containers request and limit `cpu: 500m`, `memory: 512Mi` (the sidecar uses 100-200m / 128Mi).
Readiness probes keep a pod out of its Service until it can serve (`/readyz` waits for the model);
liveness probes let the kubelet restart a hung container.

## Services and routing

| Service | Type | Port(s) | Backends | Reachable from |
|---|---|---|---|---|
| `cloudflow-ingress-svc` | NodePort | 8080, **nodePort 30080** -> 8080 | 2 preprocessor pods | any node IP (via SSH tunnel) |
| `cloudflow-inference-svc` | ClusterIP | 5000 (API), 9090 (metrics) | 3 inference pods | inside the cluster |
| `cloudflow-storage-svc` | ClusterIP | 8000 | 1 storage pod | inside the cluster |

| Endpoint | Service | Purpose |
|---|---|---|
| `GET /` | preprocessor | HTML upload page |
| `POST /upload` | preprocessor | full pipeline, returns prediction JSON |
| `GET /results?limit=N` | preprocessor | recent stored records (proxied from storage) |
| `GET /healthz` | all three | liveness |
| `POST /classify` | inference | classify one image and persist it |
| `GET /readyz` | inference | readiness; reports the active model |
| `GET /metrics` | metrics-collector (:9090) | Prometheus metrics |
| `POST /records`, `GET /records`, `GET /records/{id}`, `GET /records/{id}/image` | storage | persistence API |

Components only use Service DNS names; no pod IPs are hard-coded, so replacement pods are invisible to callers.

## Persistence design

`storage/storageclass.yaml` (`kubernetes.io/no-provisioner`, `WaitForFirstConsumer`) ->
`storage/pv.yaml` (local PV, `/data/cloudflow`, nodeAffinity node3, `Retain`) ->
`storage/pvc.yaml` (`cloudflow-data-pvc`, 5Gi RWO) -> mounted at `/data/cloudflow` by
`deployments/storage-deployment.yaml` (1 replica, `Recreate`, `nodeSelector: kubernetes.io/hostname: node3`, `fsGroup: 10001`).
A single replica is deliberate: SQLite is single-writer and a node-local volume cannot attach to two hosts.
Before the first deploy, `/data/cloudflow` must exist on node3 and be owned by 10001 (`scripts/prepare_node3.sh`).

## Repository layout

```
Project/CloudFlow/
├── Dockerfile                 # ingress / preprocessor  -> cloudflow-ingress:local
├── Dockerfile.inference       # classifier (ONNX Runtime, MobileNetV2) -> cloudflow-inference:local
├── Dockerfile.metrics         # metrics-collector sidecar -> cloudflow-metrics:local
├── Dockerfile.storage         # storage service -> cloudflow-storage:local
├── preprocessor/              # app.py, requirements.txt
├── inference/                 # app.py, fetch_model.py, requirements.txt
├── metrics_collector/         # collector.py, requirements.txt
├── storage_service/           # app.py, requirements.txt
├── models/                    # optional bundled model files (not committed)
├── deployments/               # preprocessor-, inference-, storage-deployment.yaml
├── services/                  # ingress-svc.yaml, inference-svc.yaml, storage-svc.yaml
├── storage/                   # storageclass.yaml, pv.yaml, pvc.yaml
├── extras/inference-hpa.yaml  # optional HPA (needs metrics-server; not applied by default)
├── kustomization.yaml         # alternative: kubectl apply -k .
├── scripts/                   # build, import, deploy, smoke and test scripts
├── tests/                     # local tests (no cluster needed)
├── results/                   # logs captured on FABRIC by the test scripts
└── docs/FABRIC_RUNBOOK.md
```

## Build and deploy on FABRIC (summary)

Full detail and troubleshooting: [`docs/FABRIC_RUNBOOK.md`](docs/FABRIC_RUNBOOK.md).

```bash
# 0. Slice with nodesReq=3, RKE2 installed, this folder copied to every node (fablib upload or git clone)
# 1. node3, once
./scripts/prepare_node3.sh
# 2. node2: build all images and save to ~/cloudflow-images.tar (no registry)
./scripts/build_images.sh
scp ~/cloudflow-images.tar ubuntu@192.168.1.1:~/ && scp ~/cloudflow-images.tar ubuntu@192.168.1.3:~/
# 3. every node: import into RKE2 containerd (k8s.io namespace)
./scripts/import_images.sh ~/cloudflow-images.tar
# 4. node1: apply storage/ -> deployments/ -> services/ and wait for rollouts
./scripts/deploy.sh
```

Equivalent manual commands (report Appendix A):

```bash
k() { sudo env KUBECONFIG=/etc/rancher/rke2/rke2.yaml /var/lib/rancher/rke2/bin/kubectl "$@"; }
k apply -f storage/ && k apply -f deployments/ && k apply -f services/
k get pods -o wide && k get svc
```

### Access from the laptop

```bash
ssh -F ~/fabric/ssh_config -i ~/fabric/slice_key -L 5555:127.0.0.1:30080 ubuntu@<node1_management_ip>
```

Then open **http://localhost:5555** for the upload page, or run
`curl -F file=@img.jpg http://127.0.0.1:5555/upload`. The key and config paths are placeholders:
never commit them or show them on screen.

## Test procedures

Run on node1 from `Project/CloudFlow`. Each script saves its full output to `results/`.

| Script | Report IDs | What it does |
|---|---|---|
| `scripts/smoke_test.sh [img]` | S4, S5 | upload through NodePort 30080, list `/results`, read sidecar `/metrics` via `kubectl exec` |
| `scripts/test_scaling.sh` | S1, S2 | baseline, scale `cloudflow-inference` 3 -> 5 (timed rollout) -> 3 |
| `scripts/test_self_healing.sh [img]` | S3, S3a, S4 | delete one inference pod, upload during recovery, time until 3/3 ready |
| `scripts/test_persistence.sh [img]` | P1-P4 | PV/PVC check, upload, delete storage pod, verify the record and file through the new pod |

Manual equivalents: `k scale deploy/cloudflow-inference --replicas=5`, `k delete pod <inference-pod>`,
`k exec <inference-pod> -c metrics-collector -- curl -s localhost:9090/metrics`.

## Verification done so far (local, not on FABRIC)

- `python -m py_compile` on all service code.
- `tests/test_pipeline.py` (5 tests) wires the three services together in-process: health/readiness,
  full upload -> classify -> store path, persistence across a restarted storage app on the same data
  directory, input rejection (415/400), and sidecar metric export. Passes in both model modes.
- All manifests parse with PyYAML and validate with `kubeconform -strict` (Kubernetes 1.30 schemas).
- All scripts pass `bash -n` and `shellcheck`.
- The four services were also run as separate local processes. A sample photo was classified as
  "Samoyed" by the ONNX model and stored on disk; the sidecar served the metrics.

Docker images were **not** built in the authoring environment (no Docker daemon). The first image
build happens on node2 (Runbook step 5).

Run the local tests yourself:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r tests/requirements-dev.txt
python -m pytest -q tests
```

## Known limitations

| Limitation | Impact | Mitigation / plan |
|---|---|---|
| Not yet validated live on FABRIC | integration issues may appear on first deploy | runbook, troubleshooting table and scripted tests |
| Single storage replica on a node-local PV | node3 is a single point of failure for data | data survives pod restarts; replicated storage is future work |
| No container registry | images must be saved and imported on each node | `:local` tags + `IfNotPresent`; scripted build/import |
| No Ingress controller or TLS | plain HTTP on a NodePort | SSH tunnel encrypts laptop -> node1 |
| Manual scaling by default | replica counts fixed unless changed | optional `extras/inference-hpa.yaml` (needs metrics-server) |
| No authentication on `/upload` | anyone with tunnel access can upload | tunnel requires FABRIC credentials |
| Slice lease expiry / IPv6-only sites | cluster lost on expiry; nodes may not reach GitHub | renew lease; bundle model files in `models/` |

## Future work

1. Run the deployment and tests on FABRIC and commit the logs in `results/`.
2. Private registry (in-cluster or GHCR) to replace save/import.
3. Prometheus scraping the sidecars, then an HPA on CPU and on p95 latency via Prometheus Adapter.
4. Replicated storage (Longhorn / NFS / Ceph) and a replicated metadata database.
5. NGINX Ingress + cert-manager for HTTPS, plus API-key auth on `/upload`.
6. CI/CD with GitHub Actions; GitOps with Argo CD or Flux.
7. GPU inference with the ONNX Runtime CUDA provider.

No credentials, SSH keys or FABRIC configuration files are stored in this repository.
