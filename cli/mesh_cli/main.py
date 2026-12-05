import os

import httpx
import typer
from rich.console import Console
from rich.table import Table

app = typer.Typer(help="Inspect nodes and submit allowlisted demo jobs.")
console = Console()


def request(method: str, path: str, **kwargs):
    token = os.getenv("MESH_API_TOKEN", "")
    if not token:
        console.print("[red]Set MESH_API_TOKEN first[/red]")
        raise typer.Exit(1)
    url = os.getenv("MESH_COORDINATOR_URL", "http://127.0.0.1:8000").rstrip("/") + path
    try:
        response = httpx.request(method, url, headers={"Authorization": f"Bearer {token}"}, timeout=10, **kwargs)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError as exc:
        console.print(f"[red]Coordinator request failed: {exc}[/red]")
        raise typer.Exit(1) from exc


@app.command()
def status():
    table = Table("Host", "Status", "OS", "Cores", "RAM (GiB)", "CPU %", "Architecture")
    for n in request("GET", "/api/v1/nodes"):
        table.add_row(n["hostname"], n["status"], n["operating_system"], str(n["cpu_logical_cores"]),
                      f"{n['total_ram_bytes']/1024**3:.1f}", f"{n['cpu_utilization_percent']:.1f}", n["architecture"])
    console.print(table)


@app.command()
def node(node_id: str):
    console.print_json(data=request("GET", f"/api/v1/nodes/{node_id}"))


@app.command("job-submit")
def job_submit(
    name: str,
    cpu_cores: int = typer.Option(1, min=1),
    memory_gib: float = typer.Option(0.1, min=0.01),
    numbers: str = typer.Option("1,2,3", help="Comma-separated integers for sum_ints"),
):
    """Submit a built-in sum job for execution by an online agent."""
    try:
        values = [int(value.strip()) for value in numbers.split(",") if value.strip()]
    except ValueError as exc:
        raise typer.BadParameter("use comma-separated integers", param_hint="--numbers") from exc
    job = request("POST", "/api/v1/jobs", json={
        "name": name, "required_cpu_cores": cpu_cores,
        "required_memory_bytes": int(memory_gib * 1024**3),
        "operation": "sum_ints", "numbers": values,
    })
    console.print_json(data=job)


@app.command("jobs")
def jobs():
    table = Table("Job ID", "Name", "Status", "Node", "CPU", "Memory (GiB)", "Result")
    for job in request("GET", "/api/v1/jobs"):
        result = job.get("result")
        table.add_row(job["job_id"], job["name"], job["status"], job["node_id"] or "—",
                      str(job["required_cpu_cores"]), f"{job['required_memory_bytes']/1024**3:.2f}",
                      str(result) if result is not None else "—")
    console.print(table)


@app.command("job")
def job(job_id: str):
    console.print_json(data=request("GET", f"/api/v1/jobs/{job_id}"))


if __name__ == "__main__":
    app()
