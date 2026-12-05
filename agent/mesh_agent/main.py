import hashlib
import os
import platform
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

import httpx
import psutil

HEARTBEAT_SECONDS = 5
CONTAINER_RUNTIME = os.getenv("MESH_CONTAINER_RUNTIME", "podman")
RUNNER_IMAGE = os.getenv("MESH_RUNNER_IMAGE", "meshcompute/python-runner:0.1")
JOB_TIMEOUT_SECONDS = 300
MAX_OUTPUT_BYTES = 16_384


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


def _read_limited(stream, chunks: list[bytes]) -> None:
    kept = 0
    while data := stream.read(4096):
        if kept < MAX_OUTPUT_BYTES:
            part = data[:MAX_OUTPUT_BYTES - kept]
            chunks.append(part)
            kept += len(part)


def execute_python_job(job: dict) -> str:
    source = job.get("source_code")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("Python job has no source code")
    cpu = int(job["required_cpu_cores"])
    memory = int(job["required_memory_bytes"])
    job_root = Path.home() / ".meshcompute" / "jobs"
    job_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="meshcompute-job-", dir=job_root) as workdir:
        script = Path(workdir) / "main.py"
        script.write_text(source, encoding="utf-8")
        mount = f"type=bind,source={workdir},target=/job,readonly"
        container_name = f"mesh-job-{uuid.uuid4().hex}"
        command = [
            CONTAINER_RUNTIME, "run", "--rm", f"--name={container_name}", "--pull=never", "--network=none",
            f"--cpus={cpu}", f"--memory={memory}", "--pids-limit=64", "--read-only",
            "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m", "--cap-drop=ALL",
            "--security-opt=no-new-privileges", "--user=10001:10001",
            "--mount", mount, "--workdir=/job", RUNNER_IMAGE, "python", "/job/main.py",
        ]
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except FileNotFoundError as exc:
            raise ValueError(f"{CONTAINER_RUNTIME} CLI is not installed on this agent") from exc
        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []
        readers = [
            threading.Thread(target=_read_limited, args=(process.stdout, stdout_chunks), daemon=True),
            threading.Thread(target=_read_limited, args=(process.stderr, stderr_chunks), daemon=True),
        ]
        for reader in readers:
            reader.start()
        try:
            return_code = process.wait(timeout=JOB_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired as exc:
            try:
                subprocess.run([CONTAINER_RUNTIME, "kill", container_name], timeout=10, check=False,
                               capture_output=True)
            except (OSError, subprocess.TimeoutExpired):
                pass
            finally:
                process.kill()
                process.wait()
            raise ValueError(f"Python job exceeded {JOB_TIMEOUT_SECONDS} seconds") from exc
        for reader in readers:
            reader.join(timeout=2)
        stdout = b"".join(stdout_chunks).decode("utf-8", errors="replace")
        stderr = b"".join(stderr_chunks).decode("utf-8", errors="replace")
        if return_code:
            message = stderr.strip() or f"Container exited with status {return_code}"
            raise ValueError(message[:500])
        return stdout + ("\n[output truncated]" if len(stdout.encode()) >= MAX_OUTPUT_BYTES else "")


def execute_job(job: dict) -> int | str:
    """Run allowlisted built-ins or user Python in the constrained local runner container."""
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
    if operation == "python":
        return execute_python_job(job)
    raise ValueError("Unsupported operation")


def process_one_job(client: httpx.Client, url: str, headers: dict, node_id: str) -> None:
    response = client.get(f"{url}/api/v1/nodes/{node_id}/jobs/next", headers=headers)
    response.raise_for_status()
    job = response.json()
    if job is None:
        return
    try:
        result = {"result": execute_job(job)}
        print(f"Completed job {job['job_id']}: {result['result'][:160] if isinstance(result['result'], str) else result['result']}", flush=True)
    except (ValueError, TypeError, OSError) as exc:
        result = {"error": str(exc)[:500]}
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


