# Running CloudFlow on FABRIC: step by step

All paths are relative to `Project/CloudFlow/`. `k` is the RKE2 kubectl helper; the scripts define
it themselves, but for interactive use add it to `~/.bashrc` on node1:

```bash
k() { sudo env KUBECONFIG=/etc/rancher/rke2/rke2.yaml /var/lib/rancher/rke2/bin/kubectl "$@"; }
```

## 1. Provision the slice (FABRIC JupyterHub)
1. Open the RKE2 notebook and set **`nodesReq=3`** (node1 = control plane, node2/node3 = workers).
2. Run the cells one at a time (not "Run All"; the notebook can delete an existing slice with the same name).
3. When the slice is `StableOK`, print the SSH commands and save node1's management IP:
   ```python
   for node in slice.get_nodes():
       print(node.get_name(), node.get_management_ip()); print(node.get_ssh_command())
   ```
4. Extend the lease so it outlasts your recording session.

## 2. Install RKE2 and verify
Run the notebook's Ansible cells, then on node1:
```bash
k get nodes -o wide     # 3 nodes Ready, INTERNAL-IP 192.168.1.1/.2/.3
```
Copy node3's exact NAME. If it is not `node3`, edit `storage/pv.yaml` and
`deployments/storage-deployment.yaml` (both pin `kubernetes.io/hostname`).

## 3. Put this repository on every node
**Option A (recommended): fablib upload.** Upload `Project/CloudFlow` to JupyterHub as
`~/work/cloudflow`, then:
```python
for node in slice.get_nodes():
    node.upload_directory('/home/fabric/work/cloudflow', '/home/ubuntu/')
```
**Option B: git clone** (only if the node has a route to GitHub; many FABRIC sites are IPv6-only):
```bash
git clone https://github.com/HamedDiakite/CSC-581.git && cd CSC-581/Project/CloudFlow
```
On IPv6-only nodes the inference build cannot download the model; in that case put
`mobilenetv2-12.onnx` and `imagenet_classes.txt` into `models/` before uploading (see `models/README.md`).

## 4. Prepare node3 (once)
```bash
./scripts/prepare_node3.sh     # mkdir /data/cloudflow; chown 10001:10001
```

## 5. Build and import images (no registry)
On node2:
```bash
which docker || (sudo apt-get update && sudo apt-get install -y docker.io)
./scripts/build_images.sh                    # builds 4 images, writes ~/cloudflow-images.tar
scp ~/cloudflow-images.tar ubuntu@192.168.1.1:~/
scp ~/cloudflow-images.tar ubuntu@192.168.1.3:~/
```
On **each** of node1, node2 and node3:
```bash
./scripts/import_images.sh ~/cloudflow-images.tar
```

## 6. Deploy and verify (node1)
```bash
./scripts/deploy.sh
```
Expected: `cloudflow-preprocessor` 2/2, `cloudflow-inference` 3/3 (each pod `2/2` containers),
`cloudflow-storage` 1/1 on node3, PVC `Bound`, services `8080:30080/TCP`, `5000/TCP,9090/TCP`, `8000/TCP`.

| Symptom | Likely cause | Fix |
|---|---|---|
| `ErrImagePull` / `ImagePullBackOff` | image not imported on that node | re-run step 5 import on that node |
| storage pod `Pending` | node name in PV / nodeSelector differs from `k get nodes` | fix the hostname in both files |
| storage `CrashLoopBackOff` or `/healthz` 503 | `/data/cloudflow` not owned by 10001 | `./scripts/prepare_node3.sh` on node3 |
| `provided port is already allocated` | another Service holds NodePort 30080 | delete it; `deploy.sh` checks for this |
| inference responses say `deterministic-fallback` | model not downloaded at build time | add files to `models/`, rebuild, re-import |

Debug with `k describe pod <pod>` and `k logs <pod> -c <container>`.

## 7. Tests (node1) - each writes a log to `results/`
```bash
./scripts/smoke_test.sh [image.jpg]       # S4/S5: upload via NodePort, /results, sidecar /metrics
./scripts/test_scaling.sh                 # S1/S2: 3 -> 5 -> 3 with timings
./scripts/test_self_healing.sh            # S3/S3a/S4: delete an inference pod, time recovery
./scripts/test_persistence.sh             # P1-P4: upload, delete storage pod, read data back
```
Without an argument the scripts generate a test JPEG (needs Pillow or ImageMagick on node1);
otherwise copy a JPEG to node1 and pass its path.

## 8. Access from the Mac (VS Code terminal)
```bash
ssh -F ~/fabric/ssh_config -i ~/fabric/slice_key \
    -L 5555:127.0.0.1:30080 ubuntu@<node1_management_ip>     # IPv6: ubuntu@[2001:...]
```
Then open http://localhost:5555 (upload page) or, in a second tab:
```bash
curl -F file=@img.jpg http://127.0.0.1:5555/upload
```
Key and config paths are placeholders. Never commit them or show them in a recording.
