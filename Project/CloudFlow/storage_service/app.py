"""CloudFlow Tier 3: storage and metadata service.

Single-replica FastAPI service pinned to node3. Image files and a SQLite
metadata database live under DATA_DIR (/data/cloudflow), which is the mount
point of the PersistentVolumeClaim backed by a local PV on node3. Because the
data is on the PV and not in the container, it survives pod deletion.
"""
import json
import logging
import os
import sqlite3
import time
import uuid
from contextlib import closing

import aiofiles
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse

DATA_DIR = os.getenv("DATA_DIR", "/data/cloudflow")
IMAGE_DIR = os.path.join(DATA_DIR, "images")
DB_PATH = os.path.join(DATA_DIR, "cloudflow.db")
POD_NAME = os.getenv("POD_NAME", "local")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s storage %(message)s")
log = logging.getLogger(__name__)

app = FastAPI(title="CloudFlow storage")


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


@app.on_event("startup")
def startup() -> None:
    os.makedirs(IMAGE_DIR, exist_ok=True)
    with closing(db()) as conn, conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS records (
                   id TEXT PRIMARY KEY,
                   created_at REAL NOT NULL,
                   filename TEXT,
                   image_path TEXT NOT NULL,
                   label TEXT,
                   confidence REAL,
                   metadata TEXT NOT NULL,
                   stored_by TEXT
               )"""
        )
        count = conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
    log.info("storage ready at %s with %d existing records (pod=%s)", DATA_DIR, count, POD_NAME)


def row_to_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "created_at": row["created_at"],
        "filename": row["filename"],
        "label": row["label"],
        "confidence": row["confidence"],
        "stored_by": row["stored_by"],
        "metadata": json.loads(row["metadata"]),
    }


@app.get("/healthz")
def healthz() -> JSONResponse:
    writable = os.access(DATA_DIR, os.W_OK)
    body = {"status": "ok" if writable else "data dir not writable", "pod": POD_NAME, "data_dir": DATA_DIR}
    return JSONResponse(body, status_code=200 if writable else 503)


@app.post("/records", status_code=201)
async def create_record(file: UploadFile = File(...), metadata: str = Form("{}")) -> dict:
    try:
        meta = json.loads(metadata)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="metadata must be JSON") from exc
    record_id = uuid.uuid4().hex[:12]
    image_path = os.path.join(IMAGE_DIR, f"{record_id}.png")
    async with aiofiles.open(image_path, "wb") as fh:
        await fh.write(await file.read())
    with closing(db()) as conn, conn:
        conn.execute(
            "INSERT INTO records VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record_id,
                time.time(),
                meta.get("filename") or file.filename,
                image_path,
                meta.get("label"),
                meta.get("confidence"),
                json.dumps(meta),
                POD_NAME,
            ),
        )
    log.info("stored record %s (%s)", record_id, meta.get("label"))
    return {"id": record_id, "image_path": image_path, "stored_by": POD_NAME}


@app.get("/records")
def list_records(limit: int = 20) -> dict:
    limit = max(1, min(limit, 500))
    with closing(db()) as conn:
        total = conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
        rows = conn.execute("SELECT * FROM records ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return {"total": total, "served_by": POD_NAME, "records": [row_to_dict(r) for r in rows]}


@app.get("/records/{record_id}")
def get_record(record_id: str) -> dict:
    with closing(db()) as conn:
        row = conn.execute("SELECT * FROM records WHERE id = ?", (record_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="record not found")
    return row_to_dict(row) | {"served_by": POD_NAME}


@app.get("/records/{record_id}/image")
def get_image(record_id: str) -> FileResponse:
    with closing(db()) as conn:
        row = conn.execute("SELECT image_path FROM records WHERE id = ?", (record_id,)).fetchone()
    if row is None or not os.path.exists(row["image_path"]):
        raise HTTPException(status_code=404, detail="image not found")
    return FileResponse(row["image_path"], media_type="image/png")
