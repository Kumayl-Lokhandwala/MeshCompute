import os
import httpx
import typer
from rich.console import Console
from rich.table import Table
app=typer.Typer(); console=Console()
def fetch(path:str):
    token=os.getenv('MESH_API_TOKEN','')
    if not token: console.print('[red]Set MESH_API_TOKEN first[/red]'); raise typer.Exit(1)
    try:
        response=httpx.get(os.getenv('MESH_COORDINATOR_URL','http://127.0.0.1:8000').rstrip('/')+path,headers={'Authorization':f'Bearer {token}'},timeout=5); response.raise_for_status(); return response.json()
    except httpx.HTTPError as exc: console.print(f'[red]Coordinator request failed: {exc}[/red]'); raise typer.Exit(1)
@app.command()
def status():
    table=Table('Host','Status','OS','Cores','RAM (GiB)','CPU %','Architecture')
    for n in fetch('/api/v1/nodes'): table.add_row(n['hostname'],n['status'],n['operating_system'],str(n['cpu_logical_cores']),f"{n['total_ram_bytes']/1024**3:.1f}",f"{n['cpu_utilization_percent']:.1f}",n['architecture'])
    console.print(table)
@app.command()
def node(node_id:str): console.print_json(data=fetch(f'/api/v1/nodes/{node_id}'))

