# MeshCompute M1

MeshCompute M1 provides authenticated node registration and heartbeat monitoring for trusted development LANs. Workloads and job scheduling are intentionally out of scope.

## Setup (Windows PowerShell or macOS shell)

Install Python 3.12 and uv, copy `.env.example` to `.env` on each laptop, and edit the values. Use the same `MESH_API_TOKEN` on every machine; set `MESH_COORDINATOR_URL` to the coordinator LAN address on worker machines. Then, from the repository root:

```sh
uv sync --extra dev
```

On Windows set the coordinator token for the session with `$env:MESH_API_TOKEN="replace-with-a-long-random-token"`. On macOS use `export MESH_API_TOKEN="replace-with-a-long-random-token"`. Set the same value on every agent and CLI.

## Run

Coordinator laptop (LAN only, bind to its private LAN address): `uv run --env-file .env uvicorn coordinator.app.main:app --host 0.0.0.0 --port 8000`. Restrict inbound port 8000 to the trusted LAN in the host firewall. Do not port-forward it to the internet.

On each worker set `MESH_COORDINATOR_URL` to `http://<coordinator-lan-ip>:8000` in its `.env`, then run `uv run --env-file .env --directory agent python -m mesh_agent.main`. Agent identity persists at `~/.meshcompute/node-id`; override with `MESH_AGENT_STATE`.

Show the cluster with `uv run --env-file .env --directory cli mesh status`; inspect one node with `uv run --env-file .env --directory cli mesh node <node-uuid>`. Verify coordinator health at `http://<coordinator-lan-ip>:8000/health` and node registration with the CLI. Offline status is refreshed on node list/inspect requests when the last heartbeat is older than 15 seconds.

Run checks with `uv run pytest` and `uv run ruff check .`.

## M1 limitations

The shared bearer token is a trusted-LAN development credential; HTTP is unencrypted. Use only on a controlled LAN. SQLite is local to the coordinator. Offline transitions are evaluated when node data is read, rather than by a separate background worker. The agent performs an immediate registration attempt followed by five-second heartbeat cycles and retries connection errors.

