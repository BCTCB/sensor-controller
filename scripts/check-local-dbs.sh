#!/bin/bash
# Independent test database on a local PostgreSQL server and disposable Neo4j.
set -euo pipefail
cd "$(dirname "$0")/.."
export POSTGRES_USER="${PGUSER:-$(id -un)}" POSTGRES_PORT="${PGPORT:-5432}"
export POSTGRES_PASSWORD="${PGPASSWORD:-}" POSTGRES_DB="sensor_check_$(openssl rand -hex 10)"
export PGUSER="$POSTGRES_USER" PGPORT="$POSTGRES_PORT" PGHOST=127.0.0.1
export NEO4J_PORT=27688
export NEO4J_PASSWORD="$(openssl rand -hex 18)"
work=$(mktemp -d /tmp/sensor-check.XXXXXXXX)
export NEO4J_CONF="$work"
created=no
started=no
cleanup() {
  if [[ $started == yes ]]; then neo4j stop || return 1; fi
  if [[ $created == yes ]]; then dropdb -w "$POSTGRES_DB"; fi
  rm -rf -- "$work"
}
trap cleanup EXIT
cp /opt/homebrew/opt/neo4j/libexec/conf/*logs.xml "$work/"
cat > "$work/neo4j.conf" <<CONF
server.directories.data=$work/data
server.directories.logs=$work/logs
server.directories.run=$work/run
server.directories.plugins=$work/plugins
server.directories.import=$work/import
server.bolt.listen_address=127.0.0.1:$NEO4J_PORT
server.http.enabled=false
server.memory.heap.initial_size=256m
server.memory.heap.max_size=512m
server.memory.pagecache.size=128m
server.jvm.additional=-Djava.net.preferIPv4Stack=true
CONF
createdb -w -T template0 "$POSTGRES_DB"
created=yes
neo4j-admin dbms set-initial-password "$NEO4J_PASSWORD"
neo4j start
started=yes
verify() {
  .venv/bin/python - "$1" "$2" <<'PY'
import sys
import time
from fastapi.testclient import TestClient
from backend.main import app

expected = dict(zip(("postgresql", "neo4j"), [v == "up" for v in sys.argv[1:]]))
ok = all(expected.values())
with TestClient(app) as client:
    for _ in range(20):
        live = client.get("/health/live")
        assert live.status_code == 200 and live.json() == {"status": "alive"}
        result = client.get("/health/ready")
        if result.json()["dependencies"] == expected:
            break
        time.sleep(1)
    print(result.status_code, result.json())
    assert result.status_code == (200 if ok else 503)
    assert result.json() == {"status": "ready" if ok else "unavailable", "dependencies": expected}
PY
}
verify up up
.venv/bin/python -m alembic current
RUN_DB_TESTS=1 .venv/bin/python -m pytest -q backend
for allow in false true; do
  psql -X -w -d postgres -v ON_ERROR_STOP=1 -c "ALTER DATABASE $POSTGRES_DB ALLOW_CONNECTIONS $allow"
  if [[ $allow == false ]]; then verify down up; else verify up up; fi
done
neo4j stop
started=no
verify up down
neo4j start
started=yes
verify up up
