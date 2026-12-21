#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose version
docker info --format 'Docker Engine {{.ServerVersion}}'
export COMPOSE_FILE="$PWD/compose.yaml"
export COMPOSE_PROJECT_NAME="sensor11check$(date +%s)$$"
export POSTGRES_PASSWORD="$(openssl rand -hex 18)"
export NEO4J_PASSWORD="$(openssl rand -hex 18)"
export POSTGRES_USER=sensor POSTGRES_DB=sensor
export POSTGRES_PORT=25432 NEO4J_PORT=27687
export POSTGRES_HOST=127.0.0.1 NEO4J_HOST=127.0.0.1
export COMPOSE_PROFILES=
docker compose config -q
trap 'docker compose down -v' EXIT
docker compose up -d postgres neo4j
.venv/bin/python - <<'PY'
import os
import time
import subprocess
from fastapi.testclient import TestClient
from backend.main import app

client = TestClient(app)
def verify(pg, graph):
    expected = {"postgresql": pg, "neo4j": graph}
    for _ in range(60):
        live = client.get("/health/live")
        assert live.status_code == 200 and live.json() == {"status": "alive"}
        r = client.get("/health/ready")
        if r.json()["dependencies"] == expected:
            assert r.status_code == (200 if pg and graph else 503)
            assert r.json() == {"status": "ready" if pg and graph else "unavailable",
                                "dependencies": expected}
            print(r.status_code, r.json(), flush=True)
            return
        time.sleep(2)
    raise RuntimeError(r.text)

verify(True, True)
subprocess.run([".venv/bin/python", "-m", "pytest", "-q", "backend"], check=True,
               env=dict(os.environ, RUN_DB_TESTS="1"))
for service in ("postgres", "neo4j"):
    subprocess.run(["docker", "compose", "stop", service], check=True)
    verify(service != "postgres", service != "neo4j")
    subprocess.run(["docker", "compose", "start", service], check=True)
    verify(True, True)
PY
