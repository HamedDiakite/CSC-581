"""Local, cluster-free tests for the CloudFlow services.

The three HTTP hops (preprocessor -> inference -> storage) are wired together
in-process with FastAPI TestClients, so the full request path runs without
Kubernetes. Run from Project/CloudFlow:  python -m pytest -q tests
"""
import importlib.util
import io
import json
import sys
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def jpeg(color=(200, 40, 40), size=(640, 480)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture()
def stack(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("STATS_PORT", "18080")
    storage = load("cf_storage", "storage_service/app.py")
    inference = load("cf_inference", "inference/app.py")
    pre = load("cf_pre", "preprocessor/app.py")
    s_client = TestClient(storage.app).__enter__()
    i_client = TestClient(inference.app).__enter__()

    # Route the services' outbound httpx calls to the in-process apps.
    def router(request: httpx.Request) -> httpx.Response:
        target = s_client if request.url.port == 8000 else i_client
        r = target.request(request.method, request.url.path + ("?" + request.url.query.decode() if request.url.query else ""),
                           content=request.content, headers=dict(request.headers))
        return httpx.Response(r.status_code, content=r.content, headers=r.headers)

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(router), **kw))
    p_client = TestClient(pre.app).__enter__()
    yield {"pre": p_client, "inf": i_client, "sto": s_client, "storage": storage, "inference": inference}
    for c in (p_client, i_client, s_client):
        c.__exit__(None, None, None)


def test_health_endpoints(stack):
    assert stack["pre"].get("/healthz").json()["status"] == "ok"
    assert stack["inf"].get("/healthz").status_code == 200
    ready = stack["inf"].get("/readyz").json()
    assert ready["ready"] is True and ready["model"] in ("mobilenetv2-onnx", "deterministic-fallback")
    assert stack["sto"].get("/healthz").status_code == 200
    assert "<form" in stack["pre"].get("/").text


def test_end_to_end_upload_and_persistence(stack):
    r = stack["pre"].post("/upload", files={"file": ("red.jpg", jpeg(), "image/jpeg")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["stored"] is True and body["record_id"]
    assert body["label"] and 0 <= body["confidence"] <= 1
    rec = stack["sto"].get(f"/records/{body['record_id']}").json()
    assert rec["label"] == body["label"]
    img = stack["sto"].get(f"/records/{body['record_id']}/image")
    assert img.status_code == 200 and Image.open(io.BytesIO(img.content)).size == (224, 224)
    assert stack["pre"].get("/results").json()["total"] == 1

    # Simulate a storage pod restart: a fresh app instance on the same DATA_DIR still has the record.
    restarted = load("cf_storage_restarted", "storage_service/app.py")
    with TestClient(restarted.app) as c2:
        assert c2.get(f"/records/{body['record_id']}").status_code == 200


def test_rejects_bad_input(stack):
    assert stack["pre"].post("/upload", files={"file": ("a.txt", b"hello", "text/plain")}).status_code == 415
    assert stack["pre"].post("/upload", files={"file": ("a.jpg", b"notanimage", "image/jpeg")}).status_code == 400


def test_stats_and_sidecar_metrics(stack):
    stack["pre"].post("/upload", files={"file": ("b.jpg", jpeg((20, 20, 220)), "image/jpeg")})
    snap = stack["inference"].stats.snapshot()
    assert snap["requests_total"] >= 1
    collector = load("cf_collector", "metrics_collector/collector.py")
    collector.STATS_URL = "http://127.0.0.1:18080/stats"
    from prometheus_client import CollectorRegistry, generate_latest
    reg = CollectorRegistry()
    reg.register(collector.ClassifierCollector())
    text = generate_latest(reg).decode()
    print(text)
    assert "cloudflow_classifier_up 1.0" in text
    assert "cloudflow_inference_requests_total" in text
    assert "cloudflow_inference_latency_ms_bucket" in text


def test_manifests_parse_and_match_report():
    docs = {}
    for f in sorted(ROOT.glob("*/*.yaml")):
        for d in yaml.safe_load_all(f.read_text()):
            if d:
                docs[(d["kind"], d["metadata"]["name"])] = d
    inf = docs[("Deployment", "cloudflow-inference")]["spec"]
    assert inf["replicas"] == 3
    names = [c["name"] for c in inf["template"]["spec"]["containers"]]
    assert names == ["classifier", "metrics-collector"]
    assert docs[("Deployment", "cloudflow-preprocessor")]["spec"]["replicas"] == 2
    sto = docs[("Deployment", "cloudflow-storage")]["spec"]
    assert sto["strategy"]["type"] == "Recreate"
    assert sto["template"]["spec"]["nodeSelector"]["kubernetes.io/hostname"] == "node3"
    assert docs[("Service", "cloudflow-ingress-svc")]["spec"]["ports"][0]["nodePort"] == 30080
    assert docs[("StorageClass", "cloudflow-local")]["volumeBindingMode"] == "WaitForFirstConsumer"
    for (kind, _), d in docs.items():
        if kind == "Deployment":
            pod = d["spec"]["template"]["spec"]
            assert pod["securityContext"]["runAsUser"] == 10001 and pod["securityContext"]["runAsNonRoot"]
            for c in pod["containers"]:
                assert c["image"].endswith(":local") and c["imagePullPolicy"] == "IfNotPresent"
                assert c["securityContext"]["allowPrivilegeEscalation"] is False
