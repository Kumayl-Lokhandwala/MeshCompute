from fastapi.testclient import TestClient
from coordinator.app import main

def test_health(): assert TestClient(main.app).get('/health').json()=={'status':'ok'}
