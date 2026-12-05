# MeshCompute dashboard and compute cluster

MeshCompute provides node registration, resource-aware job placement, and one safe built-in workload (`sum_ints`). The coordinator serves a browser dashboard at `/` for inspecting nodes and submitting/tracking jobs.

## Setup

Install Python 3.12 and uv. From the repository root, install dependencies with `uv sync --extra dev`. Copy `.env.example` to `.env` on each machine and set a strong shared `MESH_API_TOKEN`. On workers, set `MESH_COORDINATOR_URL` to the coordinator LAN address. Keep `.env` private and use only on a trusted LAN.

## Run

On the coordinator, from the repository root:

```powershell
uv run --env-file .env uvicorn coordinator.app.main:app --host 0.0.0.0 --port 8000
```

Open `http://127.0.0.1:8000` on the coordinator or `http://<coordinator-lan-ip>:8000` from another trusted machine. Enter the API token in the dashboard and press **Connect**. It displays node status, CPU and RAM, and recent job state/results. The token is held in the browser tab session only.

On each worker, from its updated repository root:

```powershell
uv run --env-file .env --directory agent python -m mesh_agent.main
```

The agent heartbeats every five seconds, claims jobs assigned to its persistent node ID, runs the allowlisted `sum_ints` operation, and posts the result.

## Submit from the dashboard

Enter a job name, requested CPU cores and memory, and comma-separated integers. The agent sums the integers and returns the result. A successful example `1, 2, 3, 4` completes with result `10`. The command-line equivalent is:

```powershell
uv run --directory cli python -m mesh_cli.main job-submit sum-demo --cpu-cores 1 --memory-gib 0.1 --numbers 1,2,3,4
```

If no eligible agent is online when submitted, the job remains `queued`; queued jobs are not automatically rescheduled yet. Job APIs require bearer-token authentication.

## Verify

Run `uv run pytest` and `uv run ruff check .` from the repository root.

## Limits and security

Only integer summation is executable. Submitted code, shell commands, and container images are not accepted. This proof of dispatch runs the calculation inside the agent process, without container isolation. Do not submit untrusted workloads or expose the coordinator publicly. Queued-job rescheduling, cancellation, retries, and crash recovery remain future work. HTTP is unencrypted; use only on a trusted LAN.
