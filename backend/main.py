import os
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from fastapi import FastAPI, Response
from neo4j import GraphDatabase
from pydantic import BaseModel
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from sqlalchemy.exc import SQLAlchemyError
from fastapi.responses import JSONResponse

from backend.config import postgres_url
from backend.api import router
from backend.graph_api import router as graph_router
from backend.simulation_api import router as simulation_router
from backend.query_api import router as query_router

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
app = FastAPI(title="传感器工程台")
app.include_router(router)
app.include_router(graph_router)
app.include_router(simulation_router)
app.include_router(query_router)


@app.exception_handler(SQLAlchemyError)
def database_error(request, error):
    return JSONResponse(status_code=503, content={'detail': {'code': 'database_unavailable'}})


def check_postgres():
    engine = create_engine(postgres_url(), poolclass=NullPool, connect_args={"connect_timeout": 2})
    with engine.connect() as conn:
        return conn.exec_driver_sql("SELECT 1").scalar_one() == 1


def check_neo4j():
    host = os.getenv("NEO4J_HOST", "127.0.0.1")
    port = int(os.getenv("NEO4J_PORT", "17687"))
    with GraphDatabase.driver(
        f"bolt://{host}:{port}",
        auth=("neo4j", os.environ["NEO4J_PASSWORD"]),
        connection_timeout=2, connection_acquisition_timeout=3,
    ) as driver, driver.session(database="neo4j") as session:
        return session.run("RETURN 1 AS ok").single(strict=True)["ok"] == 1


class Readiness(BaseModel):
    status: Literal["ready", "unavailable"]
    dependencies: dict[str, bool]


@app.get("/health/live")
def live():
    return {"status": "alive"}


@app.get("/health/ready")
def ready(response: Response) -> Readiness:
    checks = {}
    for name, probe in (("postgresql", check_postgres), ("neo4j", check_neo4j)):
        try:
            checks[name] = probe()
        except Exception:
            # Driver errors can contain addresses and credentials.
            checks[name] = False
    healthy = all(checks.values())
    if not healthy:
        response.status_code = 503
    return Readiness(status="ready" if healthy else "unavailable", dependencies=checks)
