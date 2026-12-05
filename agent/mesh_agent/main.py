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


def execute_job(job: dict) -> int:
    """Execute only the built-in operation allowlist; never evaluate submitted code."""
    if job.get("operation") != "sum_ints":
        raise ValueError("Unsupported operation")
    numbers = job.get("numbers")
    if not isinstance(numbers, list) or any(type(value) is not int for value in numbers):
        raise ValueError("sum_ints requires a list of integers")
    return sum(numbers)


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
