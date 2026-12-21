from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import AwareDatetime, Field, field_validator, model_validator
from sqlalchemy import func, select

from backend.api import Body, DB, Scope, check_revision, fail, resource
from backend.db import GraphMaterialization, PublishedVersion, SimulationReading, SimulationRun, SimulationSensor, Workspace, utcnow
from backend.graph_api import Store, graph_failure, readable_version
from backend.graph_store import GraphError
from backend.simulation import aware, compare_value, generate_value, kind, number, reading, sensor_rows


router = APIRouter(prefix='/api/workspaces/{workspace_id}/versions/{version_id}')
SensorID = Annotated[str, Field(min_length=1, max_length=512)]


class CreateRun(Body):
    seed: int = Field(default=0, ge=-2147483648, le=2147483647, strict=True)
    interval_seconds: int = Field(default=5, ge=1, le=3600, strict=True)
    boundary: Literal['exclusive', 'inclusive'] = 'exclusive'


class RunPage(Body):
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)


class Control(Body):
    expected_revision: int = Field(gt=0, strict=True)
    action: Literal['pause', 'resume']


class NumericBody(Body):
    value: Decimal | None = None

    @field_validator('value', mode='before')
    @classmethod
    def finite_number(cls, value):
        try:
            parsed = number(value)
        except ValueError:
            # Do not echo a raw NaN/Infinity through the JSON validation response.
            fail(422, 'invalid_simulation_value')
        if value is not None and parsed is None:
            raise ValueError('value_must_be_number_or_null')
        return parsed


class Override(NumericBody):
    expected_revision: int = Field(gt=0, strict=True)
    sensor_id: SensorID
    mode: Literal['auto', 'value', 'missing', 'bad']

    @model_validator(mode='after')
    def valid_mode(self):
        if (self.mode == 'value' and self.value is None) or (self.mode in ('auto', 'missing') and self.value is not None):
            raise ValueError('override_value_mismatch')
        return self


class ReadingInput(NumericBody):
    sensor_id: SensorID
    observed_at: AwareDatetime = Field(default_factory=utcnow)
    quality: Literal['good', 'missing', 'bad'] = 'good'

    @model_validator(mode='after')
    def valid_quality(self):
        if (self.quality == 'good' and self.value is None) or (self.quality == 'missing' and self.value is not None):
            raise ValueError('quality_value_mismatch')
        return self


class Injection(Body):
    readings: list[ReadingInput] = Field(min_length=1, max_length=100)


class Latest(Body):
    sensor_ids: list[SensorID] = Field(min_length=1, max_length=100)
    at: AwareDatetime = Field(default_factory=utcnow)
    stale_after_seconds: int = Field(default=15, ge=0, le=86400, strict=True)

    @field_validator('sensor_ids')
    @classmethod
    def unique_ids(cls, values):
        if len(values) != len(set(values)):
            raise ValueError('duplicate_sensor_ids')
        return values


class History(Body):
    sensor_id: SensorID
    start: AwareDatetime
    end: AwareDatetime
    offset: int = Field(default=0, ge=0, strict=True)
    limit: int = Field(default=200, ge=1, le=1000, strict=True)

    @model_validator(mode='after')
    def bounded_window(self):
        if self.end < self.start or self.end - self.start > timedelta(days=7):
            raise ValueError('history_window_must_be_between_zero_and_seven_days')
        return self


def run_for(db, workspace_id, version_id, run_id, lock=False):
    resource(db, PublishedVersion, version_id, workspace_id)
    statement = select(SimulationRun).where(SimulationRun.id == run_id, SimulationRun.workspace_id == workspace_id,
                                            SimulationRun.version_id == version_id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    value = db.scalar(statement)
    if value is None:
        fail(404, 'resource_not_found')
    return value


def run_json(run):
    return {'id': run.id, 'version_id': run.version_id, 'snapshot_digest': run.snapshot_digest, 'seed': run.seed,
            'interval_seconds': run.interval_seconds, 'boundary': run.boundary, 'status': run.status,
            'tick': run.tick, 'revision': run.revision, 'overrides': run.overrides,
            'next_at': aware(run.next_at).isoformat(),
            'last_batch_at': aware(run.last_batch_at).isoformat() if run.last_batch_at else None,
            'created_at': aware(run.created_at).isoformat(), 'is_simulated': True}


def sensor_for(db, run, sensor_id):
    value = db.scalar(select(SimulationSensor).where(SimulationSensor.run_id == run.id,
                      SimulationSensor.workspace_id == run.workspace_id, SimulationSensor.version_id == run.version_id,
                      SimulationSensor.sensor_id == sensor_id))
    if value is None:
        fail(422, 'unknown_sensor')
    return value


def valid_switch(sensor, value):
    if value is not None and kind(sensor.properties) == 'switch' and value not in (0, 1):
        fail(422, 'switch_value_must_be_zero_or_one')


@router.post('/simulation-runs', status_code=201)
def create_run(version_id: str, body: CreateRun, scope: Scope, db: DB, store: Store):
    db.scalar(select(Workspace.id).where(Workspace.id == scope.id).with_for_update())
    version = readable_version(db, scope.id, version_id)
    state = db.get(GraphMaterialization, version.id)
    try:
        store.verify(scope.id, version.id, version.digest, state.counts)
        sensors = store.sensors(scope.id, version.id, version.digest)
        if len(sensors) != state.counts['sensor_count'] or len({item['sensor_id'] for item in sensors}) != len(sensors):
            raise GraphError('graph_inconsistent')
    except GraphError as error:
        graph_failure(error)
    if not sensors:
        fail(409, 'no_instantiated_sensors')
    run = SimulationRun(workspace_id=scope.id, version_id=version.id, snapshot_digest=version.digest, **body.model_dump())
    db.add(run)
    db.flush()
    for sensor in sensors:
        db.add(SimulationSensor(workspace_id=scope.id, version_id=version.id, run_id=run.id, **deepcopy(sensor)))
    db.commit()
    return dict(run_json(run), sensor_count=len(sensors))


@router.get('/simulation-runs')
def list_runs(version_id: str, scope: Scope, db: DB, query: Annotated[RunPage, Query()]):
    resource(db, PublishedVersion, version_id, scope.id)
    values = db.scalars(select(SimulationRun).where(SimulationRun.workspace_id == scope.id,
                        SimulationRun.version_id == version_id).order_by(SimulationRun.created_at.desc(), SimulationRun.id.desc())
                        .offset(query.offset).limit(query.limit))
    return {'runs': [run_json(run) for run in values]}


@router.get('/simulation-runs/{run_id}')
def get_run(version_id: str, run_id: str, scope: Scope, db: DB):
    return run_json(run_for(db, scope.id, version_id, run_id))


@router.get('/simulation-runs/{run_id}/sensors')
def get_sensors(version_id: str, run_id: str, scope: Scope, db: DB, query: Annotated[RunPage, Query()]):
    run = run_for(db, scope.id, version_id, run_id)
    values = sensor_rows(db, run)
    result = []
    for sensor in values[query.offset:query.offset + query.limit]:
        generated = generate_value(sensor.sensor_id, sensor.properties, run.seed, run.tick)
        result.append({'sensor_id': sensor.sensor_id, 'entity_id': sensor.entity_id, 'properties': sensor.properties,
                       'sources': sensor.sources, 'generation_quality': generated['quality'], 'generation_detail': generated['detail']})
    return {'total': len(values), 'sensors': result, 'is_simulated': True}


@router.post('/simulation-runs/{run_id}/control')
def control_run(version_id: str, run_id: str, body: Control, scope: Scope, db: DB):
    run = run_for(db, scope.id, version_id, run_id, lock=True)
    check_revision(run, body.expected_revision)
    run.status = 'paused' if body.action == 'pause' else 'running'
    if body.action == 'resume':
        run.next_at = utcnow()
    run.revision += 1
    db.commit()
    return run_json(run)


@router.put('/simulation-runs/{run_id}/overrides')
def override_sensor(version_id: str, run_id: str, body: Override, scope: Scope, db: DB):
    run = run_for(db, scope.id, version_id, run_id, lock=True)
    check_revision(run, body.expected_revision)
    sensor = sensor_for(db, run, body.sensor_id)
    valid_switch(sensor, body.value)
    overrides = deepcopy(run.overrides)
    if body.mode == 'auto':
        overrides.pop(body.sensor_id, None)
    else:
        overrides[body.sensor_id] = {'quality': 'good' if body.mode == 'value' else body.mode,
                                      'value': str(body.value) if body.value is not None else None}
    run.overrides, run.revision = overrides, run.revision + 1
    db.commit()
    return run_json(run)


def reading_json(row):
    return {'id': row.id, 'sensor_id': row.sensor_id, 'value': float(row.value) if row.value is not None else None,
            'observed_at': aware(row.observed_at).isoformat(), 'received_at': aware(row.received_at).isoformat(),
            'quality': row.quality, 'detail': row.detail, 'is_simulated': row.is_simulated}


@router.post('/simulation-runs/{run_id}/readings', status_code=201)
def inject_readings(version_id: str, run_id: str, body: Injection, scope: Scope, db: DB):
    run = run_for(db, scope.id, version_id, run_id, lock=True)
    rows = []
    for item in body.readings:
        sensor = sensor_for(db, run, item.sensor_id)
        valid_switch(sensor, item.value)
        rows.append(reading(db, run, item.sensor_id, item.value, item.quality, item.observed_at, 'manual_simulation'))
    db.commit()
    return {'readings': [reading_json(row) for row in rows], 'is_simulated': True}


def latest_results(db, run, body, compare=False, configurations=None):
    sensors = {row.sensor_id: row for row in db.scalars(select(SimulationSensor).where(
        SimulationSensor.workspace_id == run.workspace_id, SimulationSensor.version_id == run.version_id,
        SimulationSensor.run_id == run.id, SimulationSensor.sensor_id.in_(body.sensor_ids)))}
    if set(sensors) != set(body.sensor_ids):
        fail(422, 'unknown_sensor')
    if configurations is not None:
        if set(configurations) != set(sensors) or any(
                configurations[key]['entity_id'] != sensor.entity_id or configurations[key]['properties'] != sensor.properties
                for key, sensor in sensors.items()):
            fail(409, 'simulation_config_mismatch')
    cutoff = aware(body.at)
    ranked = select(SimulationReading.id, func.row_number().over(partition_by=SimulationReading.sensor_id,
                    order_by=(SimulationReading.observed_at.desc(), SimulationReading.id.desc())).label('rank')).where(
                    SimulationReading.workspace_id == run.workspace_id, SimulationReading.version_id == run.version_id,
                    SimulationReading.run_id == run.id, SimulationReading.sensor_id.in_(body.sensor_ids),
                    SimulationReading.observed_at <= cutoff).subquery()
    values = db.scalars(select(SimulationReading).join(ranked, SimulationReading.id == ranked.c.id).where(ranked.c.rank == 1))
    rows = {row.sensor_id: row for row in values}
    result = []
    for sensor_id in body.sensor_ids:
        sensor, row = sensors[sensor_id], rows.get(sensor_id)
        properties = configurations[sensor_id]['properties'] if configurations is not None else sensor.properties
        age = max(0, (cutoff - aware(row.observed_at)).total_seconds()) if row else None
        stale = age > body.stale_after_seconds if row else False
        item = {'sensor_id': sensor_id, 'reading': reading_json(row) if row else None, 'age_seconds': age,
                'stale': stale, 'usable': bool(row and row.quality == 'good' and not stale),
                'properties': properties, 'is_simulated': True}
        if compare:
            item['comparison'] = compare_value(sensor_id, properties, row.value if row else None,
                                               row.quality if row else None, stale, run.boundary)
        result.append(item)
    return {'run_id': run.id, 'version_id': run.version_id, 'at': cutoff.isoformat(), 'readings': result, 'is_simulated': True}


@router.post('/simulation-runs/{run_id}/readings/latest')
def latest_readings(version_id: str, run_id: str, body: Latest, scope: Scope, db: DB):
    return latest_results(db, run_for(db, scope.id, version_id, run_id), body)


@router.post('/simulation-runs/{run_id}/readings/compare')
def compare_readings(version_id: str, run_id: str, body: Latest, scope: Scope, db: DB):
    return latest_results(db, run_for(db, scope.id, version_id, run_id), body, compare=True)


@router.post('/simulation-runs/{run_id}/readings/history')
def history_readings(version_id: str, run_id: str, body: History, scope: Scope, db: DB):
    run = run_for(db, scope.id, version_id, run_id)
    sensor_for(db, run, body.sensor_id)
    statement = select(SimulationReading).where(SimulationReading.workspace_id == scope.id,
                    SimulationReading.version_id == version_id, SimulationReading.run_id == run_id,
                    SimulationReading.sensor_id == body.sensor_id, SimulationReading.observed_at >= aware(body.start),
                    SimulationReading.observed_at <= aware(body.end))
    total = db.scalar(select(func.count()).select_from(statement.subquery()))
    rows = db.scalars(statement.order_by(SimulationReading.observed_at, SimulationReading.id).offset(body.offset).limit(body.limit))
    return {'run_id': run.id, 'version_id': version_id, 'total': total,
            'readings': [reading_json(row) for row in rows], 'is_simulated': True}
