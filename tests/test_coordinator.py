import uuid

from fastapi.testclient import TestClient

from coordinator.app import main


def setup_client(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "TOKEN", "test-token")
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "test.sqlite3")
    return TestClient(main.app), {"Authorization": "Bearer test-token"}


def register_node(client, headers, cores=4, memory=8_000_000_000):
    node = {
        "node_id": str(uuid.uuid4()), "hostname": "worker", "operating_system": "test",
        "cpu_logical_cores": cores, "total_ram_bytes": memory, "available_ram_bytes": memory,
        "cpu_utilization_percent": 5, "architecture": "test",
    }
    assert client.post("/api/v1/nodes/register", json=node, headers=headers).status_code == 200
    return node


def test_health():
    assert TestClient(main.app).get("/health").json() == {"status": "ok"}


def test_job_schedules_to_lowest_cpu_eligible_node(monkeypatch, tmp_path):
    client, headers = setup_client(monkeypatch, tmp_path)
    nodes = [
        {"node_id": str(uuid.uuid4()), "hostname": "busy", "operating_system": "test", "cpu_logical_cores": 8,
         "total_ram_bytes": 16_000, "available_ram_bytes": 12_000, "cpu_utilization_percent": 80,
         "architecture": "x86_64"},
        {"node_id": str(uuid.uuid4()), "hostname": "idle", "operating_system": "test", "cpu_logical_cores": 4,
         "total_ram_bytes": 8_000, "available_ram_bytes": 4_000, "cpu_utilization_percent": 10,
         "architecture": "arm64"},
    ]
    for node in nodes:
        assert client.post("/api/v1/nodes/register", json=node, headers=headers).status_code == 200
    response = client.post("/api/v1/jobs", json={"name": "demo", "required_cpu_cores": 2,
        "required_memory_bytes": 2_000}, headers=headers)
    assert response.status_code == 200
    assert response.json()["status"] == "scheduled"
    assert response.json()["node_id"] == nodes[1]["node_id"]
    job_id = response.json()["job_id"]
    assert client.get(f"/api/v1/jobs/{job_id}", headers=headers).json()["name"] == "demo"
    assert len(client.get("/api/v1/jobs", headers=headers).json()) == 1


def test_job_queues_when_no_online_node_has_resources(monkeypatch, tmp_path):
    client, headers = setup_client(monkeypatch, tmp_path)
    response = client.post("/api/v1/jobs", json={"name": "large", "required_cpu_cores": 100,
        "required_memory_bytes": 10_000}, headers=headers)
    assert response.status_code == 200
    assert response.json()["status"] == "queued"
    assert response.json()["node_id"] is None


def test_job_api_requires_token(monkeypatch, tmp_path):
    client, _ = setup_client(monkeypatch, tmp_path)
    response = client.post("/api/v1/jobs", json={"name": "demo", "required_cpu_cores": 1,
        "required_memory_bytes": 1})
    assert response.status_code == 401


def test_agent_claims_job_and_coordinator_stores_result(monkeypatch, tmp_path):
    client, headers = setup_client(monkeypatch, tmp_path)
    worker = register_node(client, headers)
    submitted = client.post("/api/v1/jobs", headers=headers, json={
        "name": "sum-demo", "required_cpu_cores": 1, "required_memory_bytes": 1024,
        "operation": "sum_ints", "numbers": [2, 3, 5],
    }).json()
    claim = client.get(f"/api/v1/nodes/{worker['node_id']}/jobs/next", headers=headers)
    assert claim.status_code == 200
    assert claim.json()["status"] == "running"
    assert claim.json()["numbers"] == [2, 3, 5]
    result = client.post(f"/api/v1/jobs/{submitted['job_id']}/result", headers=headers,
                         params={"node_id": worker["node_id"]}, json={"result": 10})
    assert result.status_code == 200
    assert result.json()["status"] == "completed"
    assert client.get(f"/api/v1/jobs/{submitted['job_id']}", headers=headers).json()["result"] == 10


def test_dashboard_is_served():
    response = TestClient(main.app).get('/')
    assert response.status_code == 200
    assert 'MeshCompute' in response.text
    assert 'job-form' in response.text



def test_memory_fill_request_is_capped(monkeypatch, tmp_path):
    client, headers = setup_client(monkeypatch, tmp_path)
    response = client.post("/api/v1/jobs", headers=headers, json={
        "name": "oversize", "required_cpu_cores": 1,
        "required_memory_bytes": 8 * 1024**3 + 1, "operation": "memory_fill",
    })
    assert response.status_code == 422


def test_memory_fill_writes_requested_bytes(monkeypatch):
    import hashlib
    from types import SimpleNamespace

    from agent.mesh_agent import main as agent

    size = 2 * 1024**2
    monkeypatch.setattr(agent.psutil, "virtual_memory", lambda: SimpleNamespace(available=size + 5 * 1024**3))
    result = agent.execute_job({"operation": "memory_fill", "required_memory_bytes": size})
    assert result == hashlib.sha256(bytes([0xA5]) * size).hexdigest()


def test_memory_fill_refuses_without_safety_reserve(monkeypatch):
    from types import SimpleNamespace

    from agent.mesh_agent import main as agent

    size = 2 * 1024**2
    monkeypatch.setattr(agent.psutil, "virtual_memory", lambda: SimpleNamespace(available=size))
    try:
        agent.execute_job({"operation": "memory_fill", "required_memory_bytes": size})
    except ValueError as exc:
        assert "4 GiB reserve" in str(exc)
    else:
        raise AssertionError("memory_fill should enforce the available-memory reserve")


def test_python_source_is_delivered_only_to_assigned_agent(monkeypatch, tmp_path):
    client, headers = setup_client(monkeypatch, tmp_path)
    worker = register_node(client, headers)
    response = client.post("/api/v1/jobs", headers=headers, json={
        "name": "hello", "required_cpu_cores": 1, "required_memory_bytes": 1024,
        "operation": "python", "source_code": "print('hello')",
    })
    assert response.status_code == 200
    job_id = response.json()["job_id"]
    claim = client.get(f"/api/v1/nodes/{worker['node_id']}/jobs/next", headers=headers)
    assert claim.status_code == 200
    assert claim.json()["job_id"] == job_id
    assert claim.json()["source_code"] == "print('hello')"
    assert "source_code" not in client.get(f"/api/v1/jobs/{job_id}", headers=headers).json()


def test_python_job_requires_source(monkeypatch, tmp_path):
    client, headers = setup_client(monkeypatch, tmp_path)
    response = client.post("/api/v1/jobs", headers=headers, json={
        "name": "empty", "required_cpu_cores": 1, "required_memory_bytes": 1024,
        "operation": "python",
    })
    assert response.status_code == 422


def test_python_runner_uses_restricted_podman_command(monkeypatch):
    import io

    from agent.mesh_agent import main as agent

    calls = []

    class FakeProcess:
        def __init__(self, command, **kwargs):
            calls.append(command)
            self.stdout = io.BytesIO(b"hello\\n")
            self.stderr = io.BytesIO(b"")

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(agent.subprocess, "Popen", FakeProcess)
    output = agent.execute_python_job({
        "source_code": "print('hello')", "required_cpu_cores": 1,
        "required_memory_bytes": 1024,
    })
    assert output == "hello\\n"
    command = calls[0]
    assert command[0] == "podman"
    assert "--network=none" in command
    assert "--read-only" in command
    assert "--cap-drop=ALL" in command
    assert "--pull=never" in command
    assert "--privileged" not in command

