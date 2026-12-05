# MeshCompute: LAN compute dashboard

MeshCompute registers nodes, schedules resource requests, and dispatches workloads. The dashboard is served by the coordinator at `/`.

## Setup

Install Python 3.12 and uv. From the repository root, install dependencies with `uv sync --extra dev`. Copy `.env.example` to `.env` on each machine and configure the same strong `MESH_API_TOKEN`. Set `MESH_COORDINATOR_URL` to the coordinator LAN address on each worker. Keep the coordinator restricted to a trusted LAN.

For arbitrary Python jobs, install Docker Desktop on every worker and enable Linux containers. Build the fixed runner image locally on every worker from the updated repository:

```powershell
docker build -t meshcompute/python-runner:0.1 -f docker/runner/Dockerfile docker/runner
```

The agent invokes the local Docker CLI. It does not expose the Docker daemon or mount its socket into job containers. The image uses Python 3.12 and needs no Python packages.

## Run

Start the coordinator on Windows, from the repository root:

```powershell
uv run --env-file .env uvicorn coordinator.app.main:app --host 0.0.0.0 --port 8000
```

Open `http://127.0.0.1:8000` locally or `http://<coordinator-lan-ip>:8000` from a trusted machine. Enter the API token and click **Connect**.

Start each worker agent from the updated repository root:

```powershell
uv run --env-file .env --directory agent python -m mesh_agent.main
```

On macOS, use the same commands from a terminal. Build the runner image on the Mac as well.

## Submit Python code

In the dashboard choose **Run Python script**, enter a name and resource limits, then write a Python 3.12 script in the code area. For example:

```python
print("hello from", __import__("platform").system())
print("sum:", sum(range(1_000_001)))
```

The selected worker runs the script in a local container with a read-only root filesystem, no network, no added Linux capabilities, a non-root user, a process limit, CPU and memory limits, a 5-minute timeout, and a 16 KiB output cap. Only the script is mounted read-only. The dashboard displays stdout on completion and error details if the job fails. User scripts are limited to 64 KiB and Python’s standard library; dependency installation and input-file upload are not supported yet.

Built-in **Add integers** and **Memory fill and checksum** workloads remain available. Memory fill is a bounded operation run by the agent process; it supports up to 8 GiB and requires an additional 4 GiB available-memory reserve.

## Verify

Run `uv run pytest` and `uv run ruff check .` from the repository root.

## Security and limitations

This is for trusted development machines and trusted code only. Containers reduce exposure but are not a strong multi-tenant security boundary. Do not run hostile code or expose the coordinator publicly. Containerized Python jobs have no network access by default; no arbitrary shell command or image can be submitted. Queued-job rescheduling, cancellation, retries, crash recovery, and durable execution leases remain future work. HTTP is unencrypted, so use only on a trusted LAN.
