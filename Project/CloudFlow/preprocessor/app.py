"""CloudFlow Tier 1: ingress / preprocessor service.

Accepts image uploads, validates the MIME type, strips metadata, resizes the
image to the 224x224 input MobileNetV2 expects and forwards it to the inference
tier through its ClusterIP Service. Exposed outside the cluster via NodePort 30080.
"""
import io
import logging
import os
import time

import cv2
import httpx
import numpy as np
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from PIL import Image, UnidentifiedImageError

INFERENCE_URL = os.getenv("INFERENCE_URL", "http://cloudflow-inference-svc:5000")
STORAGE_URL = os.getenv("STORAGE_URL", "http://cloudflow-storage-svc:8000")
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))
REQUEST_TIMEOUT = float(os.getenv("REQUEST_TIMEOUT", "30"))
TARGET_SIZE = 224
ALLOWED_MIME = {"image/jpeg", "image/png", "image/bmp", "image/webp"}
POD_NAME = os.getenv("POD_NAME", "local")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s preprocessor %(message)s")
log = logging.getLogger(__name__)

app = FastAPI(title="CloudFlow preprocessor")

UPLOAD_PAGE = """<!doctype html>
<html><head><title>CloudFlow</title>
<style>body{font-family:sans-serif;max-width:640px;margin:40px auto}pre{background:#f4f4f4;padding:12px}</style>
</head><body>
<h1>CloudFlow image classifier</h1>
<form id="f"><input type="file" name="file" accept="image/*" required> <button>Upload</button></form>
<pre id="out">Choose an image and press Upload.</pre>
<p><a href="/results">Recent results (JSON)</a></p>
<script>
document.getElementById('f').onsubmit = async (e) => {
  e.preventDefault();
  const out = document.getElementById('out');
  out.textContent = 'Uploading...';
  const r = await fetch('/upload', {method: 'POST', body: new FormData(e.target)});
  out.textContent = JSON.stringify(await r.json(), null, 2);
};
</script></body></html>"""


def preprocess(raw: bytes) -> bytes:
    """Decode, drop metadata, convert to RGB and resize to 224x224. Returns PNG bytes."""
    try:
        img = Image.open(io.BytesIO(raw))
        img.verify()  # detects truncated / corrupt files
        img = Image.open(io.BytesIO(raw)).convert("RGB")  # re-open after verify; drops EXIF
    except (UnidentifiedImageError, OSError) as exc:
        raise HTTPException(status_code=400, detail=f"not a valid image: {exc}") from exc
    arr = np.asarray(img)
    resized = cv2.resize(arr, (TARGET_SIZE, TARGET_SIZE), interpolation=cv2.INTER_AREA)
    buf = io.BytesIO()
    Image.fromarray(resized).save(buf, format="PNG")
    return buf.getvalue()


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return UPLOAD_PAGE


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "service": "preprocessor", "pod": POD_NAME}


@app.post("/upload")
async def upload(file: UploadFile = File(...)) -> JSONResponse:
    started = time.perf_counter()
    if file.content_type not in ALLOWED_MIME:
        raise HTTPException(status_code=415, detail=f"unsupported type {file.content_type}")
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="empty file")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="file too large")

    png = preprocess(raw)
    filename = os.path.basename(file.filename or "upload")
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
            resp = await client.post(
                f"{INFERENCE_URL}/classify",
                files={"file": (filename, png, "image/png")},
            )
    except httpx.HTTPError as exc:
        log.error("inference unreachable: %s", exc)
        raise HTTPException(status_code=502, detail="inference service unavailable") from exc
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"inference error: {resp.text[:200]}")

    result = resp.json()
    result["preprocessed_by"] = POD_NAME
    result["original_bytes"] = len(raw)
    result["total_ms"] = round((time.perf_counter() - started) * 1000, 2)
    log.info("upload %s -> %s (%.1f ms)", filename, result.get("label"), result["total_ms"])
    return JSONResponse(result)


@app.get("/results")
async def results(limit: int = 20) -> JSONResponse:
    """Convenience view of the most recent stored predictions."""
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
            resp = await client.get(f"{STORAGE_URL}/records", params={"limit": limit})
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="storage service unavailable") from exc
    return JSONResponse(resp.json(), status_code=resp.status_code)
