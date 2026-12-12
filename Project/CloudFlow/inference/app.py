"""CloudFlow Tier 2: inference classifier.

Serves predictions on port 5000 (behind cloudflow-inference-svc) using a
pretrained MobileNetV2 ONNX model executed with ONNX Runtime on CPU. After each
prediction the result and image are persisted via cloudflow-storage-svc:8000.

Internal statistics are published on 127.0.0.1:8080/stats (loopback only). The
metrics-collector sidecar in the same pod reads them and re-exports them in
Prometheus format on port 9090.

If the ONNX model file is missing (e.g. the node could not download it at build
time), the service falls back to a deterministic colour-based classifier and
reports "model": "deterministic-fallback" in every response, so the pipeline can
still be demonstrated end to end. The active mode is visible on /readyz.
"""
import io
import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import numpy as np
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from PIL import Image, UnidentifiedImageError

MODEL_PATH = os.getenv("MODEL_PATH", "/app/models/mobilenetv2-12.onnx")
LABELS_PATH = os.getenv("LABELS_PATH", "/app/models/imagenet_classes.txt")
STORAGE_URL = os.getenv("STORAGE_URL", "http://cloudflow-storage-svc:8000")
STATS_PORT = int(os.getenv("STATS_PORT", "8080"))
POD_NAME = os.getenv("POD_NAME", "local")
NODE_NAME = os.getenv("NODE_NAME", "local")
REQUEST_TIMEOUT = float(os.getenv("REQUEST_TIMEOUT", "30"))
IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
FALLBACK_LABELS = ["red-dominant", "green-dominant", "blue-dominant", "bright", "dark"]
LATENCY_BUCKETS_MS = [10, 25, 50, 100, 250, 500, 1000, 2500]

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s inference %(message)s")
log = logging.getLogger(__name__)


class Stats:
    """Thread-safe counters read by the metrics-collector sidecar."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests_total = 0
        self.errors_total = 0
        self.storage_failures_total = 0
        self.latency_ms_sum = 0.0
        self.last_latency_ms = 0.0
        self.buckets = {b: 0 for b in LATENCY_BUCKETS_MS}
        self.started = time.time()

    def observe(self, latency_ms: float) -> None:
        with self.lock:
            self.requests_total += 1
            self.latency_ms_sum += latency_ms
            self.last_latency_ms = latency_ms
            for b in LATENCY_BUCKETS_MS:
                if latency_ms <= b:
                    self.buckets[b] += 1

    def incr(self, field: str) -> None:
        with self.lock:
            setattr(self, field, getattr(self, field) + 1)

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "pod": POD_NAME,
                "node": NODE_NAME,
                "model": classifier.mode,
                "uptime_seconds": round(time.time() - self.started, 1),
                "requests_total": self.requests_total,
                "errors_total": self.errors_total,
                "storage_failures_total": self.storage_failures_total,
                "latency_ms_sum": round(self.latency_ms_sum, 3),
                "last_latency_ms": round(self.last_latency_ms, 3),
                "latency_ms_buckets": {str(k): v for k, v in self.buckets.items()},
            }


class Classifier:
    def __init__(self) -> None:
        self.session = None
        self.input_name = None
        self.labels: list[str] = []
        self.mode = "loading"

    def load(self) -> None:
        if os.path.exists(MODEL_PATH):
            import onnxruntime as ort  # imported lazily so the fallback works without it

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 1  # pod CPU limit is 500m
            self.session = ort.InferenceSession(MODEL_PATH, opts, providers=["CPUExecutionProvider"])
            self.input_name = self.session.get_inputs()[0].name
            if os.path.exists(LABELS_PATH):
                with open(LABELS_PATH, encoding="utf-8") as fh:
                    self.labels = [line.strip() for line in fh if line.strip()]
            self.mode = "mobilenetv2-onnx"
        else:
            log.warning("model not found at %s; using deterministic fallback", MODEL_PATH)
            self.mode = "deterministic-fallback"
        log.info("classifier ready, mode=%s", self.mode)

    def predict(self, img: Image.Image) -> tuple[str, float, int]:
        img = img.convert("RGB").resize((224, 224))
        arr = np.asarray(img, dtype=np.float32) / 255.0
        if self.session is None:
            means = arr.mean(axis=(0, 1))
            brightness = float(means.mean())
            if brightness > 0.8:
                idx = 3
            elif brightness < 0.2:
                idx = 4
            else:
                idx = int(np.argmax(means))
            return FALLBACK_LABELS[idx], round(float(means.max()), 4), idx
        x = ((arr - IMAGENET_MEAN) / IMAGENET_STD).transpose(2, 0, 1)[np.newaxis, ...]
        logits = self.session.run(None, {self.input_name: x.astype(np.float32)})[0][0]
        exp = np.exp(logits - logits.max())
        probs = exp / exp.sum()
        idx = int(np.argmax(probs))
        label = self.labels[idx] if idx < len(self.labels) else f"class_{idx}"
        return label, round(float(probs[idx]), 4), idx


stats = Stats()
classifier = Classifier()
app = FastAPI(title="CloudFlow inference")


class StatsHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 (http.server API)
        if self.path.rstrip("/") != "/stats":
            self.send_error(404)
            return
        body = json.dumps(stats.snapshot()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:  # silence per-scrape access logs
        return


@app.on_event("startup")
def startup() -> None:
    classifier.load()
    server = ThreadingHTTPServer(("127.0.0.1", STATS_PORT), StatsHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    app.state.stats_server = server
    log.info("stats endpoint on 127.0.0.1:%d/stats", STATS_PORT)


@app.on_event("shutdown")
def shutdown() -> None:
    server = getattr(app.state, "stats_server", None)
    if server is not None:
        server.shutdown()
        server.server_close()


@app.get("/healthz")
def healthz() -> dict:
    """Liveness: the process is up and serving HTTP."""
    return {"status": "ok", "service": "inference", "pod": POD_NAME}


@app.get("/readyz")
def readyz() -> JSONResponse:
    """Readiness: only report ready once the model (or fallback) is loaded."""
    if classifier.mode == "loading":
        return JSONResponse({"ready": False}, status_code=503)
    return JSONResponse({"ready": True, "model": classifier.mode, "pod": POD_NAME})


@app.post("/classify")
async def classify(file: UploadFile = File(...)) -> JSONResponse:
    started = time.perf_counter()
    raw = await file.read()
    try:
        img = Image.open(io.BytesIO(raw))
        label, confidence, class_index = classifier.predict(img)
    except (UnidentifiedImageError, OSError) as exc:
        stats.incr("errors_total")
        raise HTTPException(status_code=400, detail=f"invalid image: {exc}") from exc
    inference_ms = round((time.perf_counter() - started) * 1000, 2)
    stats.observe(inference_ms)

    result = {
        "label": label,
        "confidence": confidence,
        "class_index": class_index,
        "model": classifier.mode,
        "inference_ms": inference_ms,
        "inference_pod": POD_NAME,
        "inference_node": NODE_NAME,
        "filename": file.filename,
    }

    record_id, storage_error = None, None
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
            resp = await client.post(
                f"{STORAGE_URL}/records",
                data={"metadata": json.dumps(result)},
                files={"file": (file.filename or "image.png", raw, "image/png")},
            )
        if resp.status_code in (200, 201):
            record_id = resp.json().get("id")
        else:
            storage_error = f"storage returned {resp.status_code}"
    except httpx.HTTPError as exc:
        storage_error = f"storage unreachable: {exc.__class__.__name__}"
    if storage_error:
        stats.incr("storage_failures_total")
        log.warning(storage_error)

    result["record_id"] = record_id
    result["stored"] = record_id is not None
    if storage_error:
        result["storage_error"] = storage_error
    return JSONResponse(result)
