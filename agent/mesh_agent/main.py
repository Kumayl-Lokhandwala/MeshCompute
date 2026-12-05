import json, os, platform, time, uuid
from pathlib import Path
import httpx, psutil

def identity_path()->Path:
    return Path(os.getenv('MESH_AGENT_STATE', str(Path.home()/'.meshcompute'/'node-id')))
def load_id()->str:
    path=identity_path(); path.parent.mkdir(parents=True,exist_ok=True)
    try: return str(uuid.UUID(path.read_text(encoding='utf-8').strip()))
    except (OSError,ValueError):
        value=str(uuid.uuid4()); path.write_text(value,encoding='utf-8'); return value
def hardware(node_id:str)->dict:
    vm=psutil.virtual_memory()
    return {'node_id':node_id,'hostname':platform.node(),'operating_system':platform.platform(),'cpu_logical_cores':psutil.cpu_count(logical=True) or 1,'total_ram_bytes':vm.total,'available_ram_bytes':vm.available,'cpu_utilization_percent':psutil.cpu_percent(interval=0.2),'architecture':platform.machine()}
def run()->None:
    url=os.getenv('MESH_COORDINATOR_URL','http://127.0.0.1:8000').rstrip('/'); token=os.getenv('MESH_API_TOKEN','')
    if not token: raise SystemExit('Set MESH_API_TOKEN before starting the agent')
    node_id=load_id(); headers={'Authorization':f'Bearer {token}'}
    with httpx.Client(timeout=5) as client:
        while True:
            try:
                data=hardware(node_id); response=client.post(f'{url}/api/v1/nodes/register',json=data,headers=headers) if first[0] else client.post(f'{url}/api/v1/nodes/{node_id}/heartbeat',json=data,headers=headers)
                if response.status_code==404: first[0]=True; continue
                response.raise_for_status(); first[0]=False
            except (httpx.HTTPError,OSError) as exc: print(f'Coordinator unavailable: {exc}; retrying in 5 seconds',flush=True)
            time.sleep(5)
first=[True]

if __name__ == '__main__':
    run()
