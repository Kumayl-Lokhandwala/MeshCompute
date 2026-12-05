# MeshCompute dashboard and compute cluster

The coordinator serves a browser dashboard at `/` for inspecting nodes and submitting jobs. MeshCompute currently supports integer summation and a bounded memory-fill/checksum task.

## Setup

Install Python 3.12 and uv. From the repository root, install dependencies with `uv sync --extra dev`. Copy `.env.example` to `.env` on each machine and set a strong shared `MESH_API_TOKEN`. On workers, set `MESH_COORDINATOR_URL` to the coordinator LAN address. Keep `.env` private and use only on a trusted LAN.

## Run

On the coordinator, from the repository root:

```powershell
uv run --env-file .env uvicorn coordinator.app.main:app --host 0.0.0.0 --port 8000
```

Open `http://127.0.0.1:8000` on the coordinator or `http://<coordinator-lan-ip>:8000` from another trusted machine. Enter the API token and click **Connect**. The dashboard displays node status, CPU and RAM, plus recent job results. The token stays in the browser tab session.

On each worker, update the agent code and start it from the repository root:

```powershell
uv run --env-file .env --directory agent python -m mesh_agent.main
```

## Submit jobs

Choose **Add integers** for a small example or **Memory fill and checksum** to allocate and write across the selected memory size. To request 8 GiB, set **Memory (GiB)** to `8`. The agent caps this workload at 8 GiB and refuses to start unless it sees the requested amount plus an additional 4 GiB of available RAM. It releases the allocation after computing and reporting a checksum.

Allow a few seconds for the agent’s next poll; the dashboard refreshes every five seconds. Memory-fill work can create memory pressure. It runs in the agent process without container isolation, so use only on a trusted development machine and close memory-heavy applications first. It does not run submitted code, shell commands, or images.

## Verify

Run `uv run pytest` and `uv run ruff check .` from the repository root.

## Limits and security

Only the two built-in operations are executable. Jobs with no eligible node remain queued; queued-job rescheduling, cancellation, retries, crash recovery and container isolation are not implemented. HTTP is unencrypted; do not expose the coordinator publicly.
