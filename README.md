# MeshCompute: LAN compute dashboard

MeshCompute registers nodes, schedules resource requests, and dispatches workloads. The coordinator serves a browser dashboard at `/`.

## Setup

Install Python 3.12, uv, and Podman on each worker. Copy `.env.example` to `.env` on each machine and configure the same strong `MESH_API_TOKEN`. Set `MESH_COORDINATOR_URL` to the coordinator LAN address on each worker. Keep the coordinator restricted to a trusted LAN.

Initialize and start Podman’s Linux VM if it is not already running, then verify the engine:

```sh
podman machine init
podman machine start
podman info
```

If Podman is already initialized, only `podman machine start` is needed. Build the runner image locally on every worker from the repository root:

```sh
podman build -t meshcompute/python-runner:0.1 -f containers/runner/Dockerfile containers/runner
```

The agent uses the local Podman CLI by default. It does not expose Podman’s service or mount its socket into job containers. The image uses Python 3.12 and needs no Python packages.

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

On macOS, use the same Python commands in a terminal. Start its Podman machine and build the runner image there as well. The runner directory is placed under the agent user’s home so Podman Desktop can bind-mount it into its VM.

## Submit Python code

In the dashboard choose **Run Python script**, enter a name and resource limits, then write a Python 3.12 script in the code area. For example:

```python
print("hello from", __import__("platform").system())
print("sum:", sum(range(1_000_001)))
```

The selected worker runs the script in a local Podman container with a read-only root filesystem, no network, no added Linux capabilities, a non-root user, a process limit, CPU and memory limits, a 5-minute timeout, and a 16 KiB output cap. Only the script is mounted read-only. User scripts are limited to 64 KiB and Python’s standard library; dependency installation and input-file upload are not supported yet.

Built-in **Add integers** and **Memory fill and checksum** workloads remain available. Memory fill is a bounded operation run by the agent process; it supports up to 8 GiB and requires an additional 4 GiB available-memory reserve.

## Verify

Run `uv run pytest` and `uv run ruff check .` from the repository root.

## Security and limitations

This is for trusted development machines and trusted code only. Containers reduce exposure but are not a strong multi-tenant security boundary. Do not run hostile code or expose the coordinator publicly. Containerized Python jobs have no network access by default; no arbitrary shell command or image can be submitted. Queued-job rescheduling, cancellation, retries, crash recovery, and durable execution leases remain future work. HTTP is unencrypted; use only on a trusted LAN.

