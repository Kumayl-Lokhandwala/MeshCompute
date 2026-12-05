from __future__ import annotations
import os, sqlite3, uuid
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Iterator
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

TOKEN = os.getenv('MESH_API_TOKEN', '')
DB_PATH = Path(os.getenv('MESH_DB_PATH', str(Path(__file__).resolve().parents[2] / 'meshcompute.db')))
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
@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True); db=sqlite3.connect(DB_PATH,timeout=10); db.row_factory=sqlite3.Row
    try:
        db.execute('CREATE TABLE IF NOT EXISTS nodes (node_id TEXT PRIMARY KEY, hostname TEXT NOT NULL, operating_system TEXT NOT NULL, cpu_logical_cores INTEGER NOT NULL, total_ram_bytes INTEGER NOT NULL, available_ram_bytes INTEGER NOT NULL, cpu_utilization_percent REAL NOT NULL, architecture TEXT NOT NULL, last_heartbeat TEXT NOT NULL, status TEXT NOT NULL)'); yield db; db.commit()
    finally: db.close()
def auth(value: str | None) -> None:
    if not TOKEN: raise HTTPException(503,'MESH_API_TOKEN is not configured')
    if value != f'Bearer {TOKEN}': raise HTTPException(401,'Invalid API token')
def write_node(data: NodeData) -> Node:
    now=datetime.now(timezone.utc).isoformat(); v=data.model_dump(); v['node_id']=str(v['node_id'])
    with connection() as db:
        db.execute('''INSERT INTO nodes VALUES (:node_id,:hostname,:operating_system,:cpu_logical_cores,:total_ram_bytes,:available_ram_bytes,:cpu_utilization_percent,:architecture,:last_heartbeat,:status) ON CONFLICT(node_id) DO UPDATE SET hostname=excluded.hostname,operating_system=excluded.operating_system,cpu_logical_cores=excluded.cpu_logical_cores,total_ram_bytes=excluded.total_ram_bytes,available_ram_bytes=excluded.available_ram_bytes,cpu_utilization_percent=excluded.cpu_utilization_percent,architecture=excluded.architecture,last_heartbeat=excluded.last_heartbeat,status='online' ''',{**v,'last_heartbeat':now,'status':'online'})
        row=db.execute('SELECT * FROM nodes WHERE node_id=?',(v['node_id'],)).fetchone()
    return Node(**dict(row))
app=FastAPI(title='MeshCompute Coordinator',version='0.1.0')
@app.get('/health')
def health() -> dict[str,str]: return {'status':'ok'}
@app.post('/api/v1/nodes/register',response_model=Node)
def register(data:NodeData,authorization:str|None=Header(default=None))->Node:
    auth(authorization); return write_node(data)
@app.post('/api/v1/nodes/{node_id}/heartbeat',response_model=Node)
def heartbeat(node_id:uuid.UUID,data:NodeData,authorization:str|None=Header(default=None))->Node:
    auth(authorization)
    if node_id != data.node_id: raise HTTPException(400,'Node ID mismatch')
    with connection() as db:
        if not db.execute('SELECT 1 FROM nodes WHERE node_id=?',(str(node_id),)).fetchone(): raise HTTPException(404,'Node not registered')
    return write_node(data)
def get_nodes()->list[Node]:
    cutoff=(datetime.now(timezone.utc)-timedelta(seconds=15)).isoformat()
    with connection() as db:
        db.execute("UPDATE nodes SET status=CASE WHEN last_heartbeat < ? THEN 'offline' ELSE 'online' END",(cutoff,)); rows=db.execute('SELECT * FROM nodes ORDER BY hostname').fetchall()
    return [Node(**dict(x)) for x in rows]
@app.get('/api/v1/nodes',response_model=list[Node])
def nodes(authorization:str|None=Header(default=None))->list[Node]: auth(authorization); return get_nodes()
@app.get('/api/v1/nodes/{node_id}',response_model=Node)
def node(node_id:uuid.UUID,authorization:str|None=Header(default=None))->Node:
    auth(authorization)
    for item in get_nodes():
        if item.node_id==node_id: return item
    raise HTTPException(404,'Node not found')
