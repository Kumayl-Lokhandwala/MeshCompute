from __future__ import annotations

import json
import os
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

TOKEN = os.getenv("MESH_API_TOKEN", "")
DB_PATH = Path(os.getenv("MESH_DB_PATH", str(Path(__file__).resolve().parents[2] / "meshcompute.db")))
OFFLINE_AFTER_SECONDS = 15


class NodeData(BaseModel):
    node_id: uuid.UUID
    hostname: str = Field(min_length=1, max_length=255)
    operating_system: str
    cpu_logical_cores: int = Field(ge=1)
    total_ram_bytes: int = Field(ge=0)
    available_ram_bytes: int = Field(ge=0)
    cpu_utilization_percent: float = Field(ge=0, le=100)
    architecture: str


class Node(NodeData):
    last_heartbeat: datetime
    status: str


class JobRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    required_cpu_cores: int = Field(ge=1)
    required_memory_bytes: int = Field(gt=0)
    operation: Literal["sum_ints", "memory_fill", "python"] = "sum_ints"
    numbers: list[int] = Field(default_factory=list, max_length=100_000)
    source_code: str | None = Field(default=None, max_length=65_536)


class Job(BaseModel):
    job_id: uuid.UUID
    name: str
    required_cpu_cores: int
    required_memory_bytes: int
    submitted_at: datetime
    status: str
    node_id: uuid.UUID | None
    operation: str = "sum_ints"
    numbers: list[int] = Field(default_factory=list)
    result: int | str | None = None
    error: str | None = None


class ClaimedJob(Job):
    source_code: str | None = None


class JobResult(BaseModel):
    result: int | str | None = None
    error: str | None = Field(default=None, max_length=500)


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS nodes (
            node_id TEXT PRIMARY KEY, hostname TEXT NOT NULL, operating_system TEXT NOT NULL,
            cpu_logical_cores INTEGER NOT NULL, total_ram_bytes INTEGER NOT NULL,
            available_ram_bytes INTEGER NOT NULL, cpu_utilization_percent REAL NOT NULL,
            architecture TEXT NOT NULL, last_heartbeat TEXT NOT NULL, status TEXT NOT NULL
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS jobs (
            job_id TEXT PRIMARY KEY, name TEXT NOT NULL, required_cpu_cores INTEGER NOT NULL,
            required_memory_bytes INTEGER NOT NULL, submitted_at TEXT NOT NULL,
            status TEXT NOT NULL, node_id TEXT, operation TEXT NOT NULL DEFAULT 'sum_ints',
            input_json TEXT NOT NULL DEFAULT '[]', result_json TEXT, error TEXT, source_code TEXT
        )""")
        columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
        for name, definition in (("operation", "TEXT NOT NULL DEFAULT 'sum_ints'"),
                                 ("input_json", "TEXT NOT NULL DEFAULT '[]'"),
                                 ("result_json", "TEXT"), ("error", "TEXT"),
                                 ("source_code", "TEXT")):
            if name not in columns:
                db.execute(f"ALTER TABLE jobs ADD COLUMN {name} {definition}")
        yield db
        db.commit()
    finally:
        db.close()


def auth(value: str | None) -> None:
    if not TOKEN:
        raise HTTPException(503, "MESH_API_TOKEN is not configured")
    if value != f"Bearer {TOKEN}":
        raise HTTPException(401, "Invalid API token")


def node_from_row(row: sqlite3.Row) -> Node:
    return Node(**dict(row))


def write_node(data: NodeData) -> Node:
    now = datetime.now(UTC).isoformat()
    values = data.model_dump()
    values["node_id"] = str(values["node_id"])
    with connection() as db:
        db.execute("""INSERT INTO nodes VALUES (
            :node_id,:hostname,:operating_system,:cpu_logical_cores,:total_ram_bytes,
            :available_ram_bytes,:cpu_utilization_percent,:architecture,:last_heartbeat,:status
        ) ON CONFLICT(node_id) DO UPDATE SET hostname=excluded.hostname,
            operating_system=excluded.operating_system,
            cpu_logical_cores=excluded.cpu_logical_cores,total_ram_bytes=excluded.total_ram_bytes,
            available_ram_bytes=excluded.available_ram_bytes,
            cpu_utilization_percent=excluded.cpu_utilization_percent,
            architecture=excluded.architecture,last_heartbeat=excluded.last_heartbeat,status='online'
        """, {**values, "last_heartbeat": now, "status": "online"})
        row = db.execute("SELECT * FROM nodes WHERE node_id=?", (values["node_id"],)).fetchone()
    return node_from_row(row)


def online_nodes() -> list[Node]:
    cutoff = (datetime.now(UTC) - timedelta(seconds=OFFLINE_AFTER_SECONDS)).isoformat()
    with connection() as db:
        db.execute("UPDATE nodes SET status=CASE WHEN last_heartbeat < ? THEN 'offline' ELSE 'online' END", (cutoff,))
        rows = db.execute("SELECT * FROM nodes WHERE status='online'").fetchall()
    return [node_from_row(row) for row in rows]


def schedule(request: JobRequest) -> Job:
    candidates = [
        node for node in online_nodes()
        if node.cpu_logical_cores >= request.required_cpu_cores
        and node.available_ram_bytes >= request.required_memory_bytes
    ]
    # Prefer lower reported CPU load, then more currently available RAM, then stable hostname order.
    candidates.sort(key=lambda node: (
        node.cpu_utilization_percent, -node.available_ram_bytes, node.hostname.lower()
    ))
    selected = candidates[0] if candidates else None
    job_id = uuid.uuid4()
    submitted_at = datetime.now(UTC)
    job = Job(
        job_id=job_id, name=request.name, required_cpu_cores=request.required_cpu_cores,
        required_memory_bytes=request.required_memory_bytes, submitted_at=submitted_at,
        status="scheduled" if selected else "queued", node_id=selected.node_id if selected else None,
        operation=request.operation, numbers=request.numbers,
    )
    with connection() as db:
        db.execute("INSERT INTO jobs (job_id,name,required_cpu_cores,required_memory_bytes,submitted_at,status,node_id,operation,input_json,source_code) VALUES (?,?,?,?,?,?,?,?,?,?)", (
            str(job.job_id), job.name, job.required_cpu_cores, job.required_memory_bytes,
            job.submitted_at.isoformat(), job.status, str(job.node_id) if job.node_id else None,
            job.operation, json.dumps(job.numbers), request.source_code,
        ))
    return job


def job_from_row(row: sqlite3.Row) -> Job:
    values = dict(row)
    values["numbers"] = json.loads(values.pop("input_json", "[]"))
    raw_result = values.pop("result_json", None)
    values["result"] = json.loads(raw_result) if raw_result is not None else None
    return Job(**values)


def claim_job(node_id: uuid.UUID) -> ClaimedJob | None:
    cutoff = (datetime.now(UTC) - timedelta(seconds=OFFLINE_AFTER_SECONDS)).isoformat()
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        node_row = db.execute("SELECT * FROM nodes WHERE node_id=? AND status='online' AND last_heartbeat>=?",
                              (str(node_id), cutoff)).fetchone()
        if node_row is None:
            return None
        row = db.execute("SELECT * FROM jobs WHERE node_id=? AND status='scheduled' ORDER BY submitted_at LIMIT 1",
                         (str(node_id),)).fetchone()
        if row is None:
            return None
        db.execute("UPDATE jobs SET status='running' WHERE job_id=? AND status='scheduled'", (row["job_id"],))
        updated = db.execute("SELECT * FROM jobs WHERE job_id=?", (row["job_id"],)).fetchone()
    return ClaimedJob(**job_from_row(updated).model_dump(), source_code=updated["source_code"])


app = FastAPI(title="MeshCompute Coordinator", version="0.2.0")
DASHBOARD_PATH = Path(__file__).resolve().parents[2] / "dashboard" / "index.html"


@app.get("/", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(DASHBOARD_PATH, media_type="text/html")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/v1/nodes/register", response_model=Node)
def register(data: NodeData, authorization: str | None = Header(default=None)) -> Node:
    auth(authorization)
    return write_node(data)


@app.post("/api/v1/nodes/{node_id}/heartbeat", response_model=Node)
def heartbeat(node_id: uuid.UUID, data: NodeData, authorization: str | None = Header(default=None)) -> Node:
    auth(authorization)
    if node_id != data.node_id:
        raise HTTPException(400, "Node ID mismatch")
    with connection() as db:
        if not db.execute("SELECT 1 FROM nodes WHERE node_id=?", (str(node_id),)).fetchone():
            raise HTTPException(404, "Node not registered")
    return write_node(data)


@app.get("/api/v1/nodes", response_model=list[Node])
def nodes(authorization: str | None = Header(default=None)) -> list[Node]:
    auth(authorization)
    cutoff = (datetime.now(UTC) - timedelta(seconds=OFFLINE_AFTER_SECONDS)).isoformat()
    with connection() as db:
        db.execute("UPDATE nodes SET status=CASE WHEN last_heartbeat < ? THEN 'offline' ELSE 'online' END", (cutoff,))
        rows = db.execute("SELECT * FROM nodes ORDER BY hostname").fetchall()
    return [node_from_row(row) for row in rows]


@app.get("/api/v1/nodes/{node_id}", response_model=Node)
def node(node_id: uuid.UUID, authorization: str | None = Header(default=None)) -> Node:
    auth(authorization)
    for item in nodes(authorization):
        if item.node_id == node_id:
            return item
    raise HTTPException(404, "Node not found")


@app.post("/api/v1/jobs", response_model=Job)
def submit_job(request: JobRequest, authorization: str | None = Header(default=None)) -> Job:
    auth(authorization)
    if request.operation == "memory_fill" and request.required_memory_bytes > 8 * 1024**3:
        raise HTTPException(422, "memory_fill is limited to 8 GiB")
    if request.operation == "python" and not (request.source_code and request.source_code.strip()):
        raise HTTPException(422, "Python jobs require source_code")
    return schedule(request)


@app.get("/api/v1/nodes/{node_id}/jobs/next", response_model=ClaimedJob | None)
def next_job(node_id: uuid.UUID, authorization: str | None = Header(default=None)) -> ClaimedJob | None:
    auth(authorization)
    return claim_job(node_id)


@app.post("/api/v1/jobs/{job_id}/result", response_model=Job)
def submit_result(job_id: uuid.UUID, result: JobResult,
                  node_id: uuid.UUID, authorization: str | None = Header(default=None)) -> Job:
    auth(authorization)
    with connection() as db:
        row = db.execute("SELECT * FROM jobs WHERE job_id=?", (str(job_id),)).fetchone()
        if row is None:
            raise HTTPException(404, "Job not found")
        if row["node_id"] != str(node_id) or row["status"] != "running":
            raise HTTPException(409, "Job is not running on this node")
        if result.error:
            db.execute("UPDATE jobs SET status='failed',error=? WHERE job_id=?", (result.error, str(job_id)))
        else:
            db.execute("UPDATE jobs SET status='completed',result_json=? WHERE job_id=?",
                       (json.dumps(result.result), str(job_id)))
        updated = db.execute("SELECT * FROM jobs WHERE job_id=?", (str(job_id),)).fetchone()
    return job_from_row(updated)


@app.get("/api/v1/jobs", response_model=list[Job])
def list_jobs(authorization: str | None = Header(default=None)) -> list[Job]:
    auth(authorization)
    with connection() as db:
        rows = db.execute("SELECT * FROM jobs ORDER BY submitted_at DESC").fetchall()
    return [job_from_row(row) for row in rows]


@app.get("/api/v1/jobs/{job_id}", response_model=Job)
def get_job(job_id: uuid.UUID, authorization: str | None = Header(default=None)) -> Job:
    auth(authorization)
    with connection() as db:
        row = db.execute("SELECT * FROM jobs WHERE job_id=?", (str(job_id),)).fetchone()
    if row is None:
        raise HTTPException(404, "Job not found")
    return job_from_row(row)
