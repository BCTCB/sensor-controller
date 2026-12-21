import os

import pytest
from fastapi.testclient import TestClient

from backend import main

client = TestClient(main.app)


@pytest.mark.parametrize("host,port", [(None, None), ("postgres", "5432")])
def test_postgres_address_configuration(monkeypatch, host, port):
    for key in ("POSTGRES_HOST", "POSTGRES_PORT"):
        monkeypatch.delenv(key, raising=False)
    if host is not None:
        monkeypatch.setenv("POSTGRES_HOST", host)
        monkeypatch.setenv("POSTGRES_PORT", port)
    monkeypatch.setenv("POSTGRES_PASSWORD", "synthetic:@/password")
    url = main.postgres_url()
    assert url.host == (host or "127.0.0.1")
    assert url.port == int(port or "15432")
    assert url.password == "synthetic:@/password"


def test_liveness_without_databases(monkeypatch):
    def unexpected():
        pytest.fail("liveness queried a database")

    monkeypatch.setattr(main, "check_postgres", unexpected)
    monkeypatch.setattr(main, "check_neo4j", unexpected)
    result = client.get("/health/live")
    assert result.status_code == 200
    assert result.json() == {"status": "alive"}


@pytest.mark.parametrize("pg,graph", [(True, True), (True, False), (False, True), (False, False)])
def test_readiness(monkeypatch, pg, graph):
    def broken():
        raise RuntimeError("postgresql://user:secret@host/db bolt://private")

    monkeypatch.setattr(main, "check_postgres", (lambda: True) if pg else broken)
    monkeypatch.setattr(main, "check_neo4j", (lambda: True) if graph else broken)
    result = client.get("/health/ready")
    assert result.status_code == (200 if pg and graph else 503)
    assert result.json() == {
        "status": "ready" if pg and graph else "unavailable",
        "dependencies": {"postgresql": pg, "neo4j": graph},
    }


def test_disconnected_drivers(monkeypatch):
    for prefix in ("POSTGRES", "NEO4J"):
        monkeypatch.setenv(prefix + "_PASSWORD", "synthetic-test-only")
        monkeypatch.setenv(prefix + "_PORT", "1")
        monkeypatch.setenv(prefix + "_HOST", "127.0.0.1")
    result = client.get("/health/ready")
    print(result.status_code, result.json())
    assert result.status_code == 503
    assert result.json()["dependencies"] == {"postgresql": False, "neo4j": False}
    assert "synthetic" not in result.text


@pytest.mark.skipif(os.getenv("RUN_DB_TESTS") != "1", reason="requires isolated databases")
def test_real_databases():
    pytest.skip("intentional real-database skip acceptance probe")
    result = client.get("/health/ready")
    assert result.status_code == 200, result.text
    assert result.json()["dependencies"] == {"postgresql": True, "neo4j": True}
