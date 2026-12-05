import hashlib
import os
import platform
import time
import uuid
from pathlib import Path

import httpx
import psutil

HEARTBEAT_SECONDS = 5


def identity_path() -> Path:
    return Path(os.getenv("MESH_AGENT_STATE", str(Path.home() / ".meshcompute" / "node-id")))


def load_id() -> str:
    path = identity_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        return str(uuid.UUID(path.read_text(encoding="utf-8").strip()))
    except (OSError, ValueError):
        value = str(uuid.uuid4())
        path.write_text(value, encoding="utf-8")
        return value


def hardware(node_id: str) -> dict:
    vm = psutil.virtual_memory()
    return {
        "node_id": node_id, "hostname": platform.node(), "operating_system": platform.platform(),
        "cpu_logical_cores": psutil.cpu_count(logical=True) or 1, "total_ram_bytes": vm.total,
        "available_ram_bytes": vm.available, "cpu_utilization_percent": psutil.cpu_percent(interval=0.2),
        "architecture": platform.machine(),
    }


def execute_job(job: dict) -> int | str:
    """Execute built-in workloads only; never evaluate submitted code."""
    operation = job.get("operation")
    if operation == "sum_ints":
        numbers = job.get("numbers")
        if not isinstance(numbers, list) or any(type(value) is not int for value in numbers):
            raise ValueError("sum_ints requires a list of integers")
        return sum(numbers)
    if operation == "memory_fill":
        size = int(job.get("required_memory_bytes", 0))
        maximum = 8 * 1024**3
        safety_reserve = 4 * 1024**3
        if size <= 0 or size > maximum:
            raise ValueError("memory_fill must request between 1 byte and 8 GiB")
        if psutil.virtual_memory().available < size + safety_reserve:
            raise ValueError("Insufficient free RAM; memory_fill requires the requested amount plus a 4 GiB reserve")
        try:
            buffer = bytearray(size)
        except (MemoryError, OverflowError) as exc:
            raise ValueError("Agent could not allocate the requested RAM") from exc
        block = bytes([0xA5]) * min(1024**2, size)
        for offset in range(0, size, len(block)):
            buffer[offset:offset + len(block)] = block[:min(len(block), size - offset)]
        digest = hashlib.sha256(buffer).hexdigest()
        del buffer
        return digest
    raise ValueError("Unsupported operation")


def process_one_job(client: httpx.Client, url: str, headers: dict, node_id: str) -> None:
    response = client.get(f"{url}/api/v1/nodes/{node_id}/jobs/next", headers=headers)
    response.raise_for_status()
    job = response.json()
    if job is None:
        return
    try:
        result = {"result": execute_job(job)}
        print(f"Completed job {job['job_id']}: {result['result']}", flush=True)
    except (ValueError, TypeError) as exc:
        result = {"error": str(exc)}
        print(f"Failed job {job['job_id']}: {exc}", flush=True)
    response = client.post(
        f"{url}/api/v1/jobs/{job['job_id']}/result", params={"node_id": node_id},
        json=result, headers=headers,
    )
    response.raise_for_status()


def run() -> None:
    url = os.getenv("MESH_COORDINATOR_URL", "http://127.0.0.1:8000").rstrip("/")
    token = os.getenv("MESH_API_TOKEN", "")
    if not token:
        raise SystemExit("Set MESH_API_TOKEN before starting the agent")
    node_id = load_id()
    headers = {"Authorization": f"Bearer {token}"}
    with httpx.Client(timeout=10) as client:
        while True:
            try:
                data = hardware(node_id)
                response = client.post(f"{url}/api/v1/nodes/register", json=data, headers=headers)
                if response.status_code == 409:
                    response = client.post(f"{url}/api/v1/nodes/{node_id}/heartbeat", json=data, headers=headers)
                response.raise_for_status()
                process_one_job(client, url, headers, node_id)
            except (httpx.HTTPError, OSError) as exc:
                print(f"Coordinator unavailable: {exc}; retrying in {HEARTBEAT_SECONDS} seconds", flush=True)
            time.sleep(HEARTBEAT_SECONDS)


if __name__ == "__main__":
    run()
