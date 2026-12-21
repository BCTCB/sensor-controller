"""Compose version-scoped graph configuration, simulated readings and source evidence."""

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import AwareDatetime, Field, field_validator

from backend.api import Body, DB, Scope, fail
from backend.db import GraphMaterialization, utcnow
from backend.graph_api import Store, graph_failure, readable_version
from backend.graph_store import GraphError
from backend.simulation_api import Latest, SensorID, latest_results, run_for


router = APIRouter(prefix='/api/workspaces/{workspace_id}/versions/{version_id}')


class DeviceReadingQuery(Body):
    run_id: str = Field(min_length=1, max_length=36)
    system: str = Field(min_length=1, max_length=200)
    device: str = Field(min_length=1, max_length=200)
    device_id: str | None = Field(default=None, min_length=1, max_length=128)
    sensor_ids: list[SensorID] | None = Field(default=None, min_length=1, max_length=100)
    expected_digest: str | None = Field(default=None, max_length=64)
    at: AwareDatetime = Field(default_factory=utcnow)
    stale_after_seconds: int = Field(default=15, ge=0, le=86400, strict=True)

    @field_validator('sensor_ids')
    @classmethod
    def unique_ids(cls, values):
        if values is not None and len(values) != len(set(values)):
            raise ValueError('duplicate_sensor_ids')
        return values


def verified_version(db, store, workspace_id, version_id):
    version = readable_version(db, workspace_id, version_id)
    state = db.get(GraphMaterialization, version.id)
    try:
        store.verify(workspace_id, version.id, version.digest, state.counts)
    except GraphError as error:
        graph_failure(error)
    return version


@router.get('/query-options')
def query_options(version_id: str, scope: Scope, db: DB, store: Store, query: Annotated[Body, Query()]):
    version = verified_version(db, store, scope.id, version_id)
    try:
        paths = store.paths(scope.id, version.id, version.digest)
    except GraphError as error:
        graph_failure(error)
    return {'version_id': version.id, 'digest': version.digest,
            'systems': sorted({item['path'][2] for item in paths}), 'devices': paths}


@router.post('/query')
def device_readings(version_id: str, body: DeviceReadingQuery, scope: Scope, db: DB, store: Store):
    run = run_for(db, scope.id, version_id, body.run_id)
    version = readable_version(db, scope.id, version_id)
    if (body.expected_digest is not None and body.expected_digest != version.digest) or run.snapshot_digest != version.digest:
        fail(409, 'snapshot_changed')
    verified_version(db, store, scope.id, version_id)
    try:
        matches = store.devices(scope.id, version.id, version.digest,
                                {'system': body.system, 'device': body.device, 'device_id': body.device_id,
                                 'module': None, 'module_is_null': None}, 0, 100)
    except GraphError as error:
        graph_failure(error)
    result = {'version_id': version.id, 'version_number': version.number, 'run_id': run.id,
              'status': 'ok', 'device': None, 'candidates': [], 'readings': [], 'source_records': [],
              'is_simulated': True, 'provenance': {'source': version.snapshot['source'],
                'snapshot_digest': version.digest, 'review': version.snapshot['review']}}
    if matches['total'] > 100:
        fail(422, 'query_too_broad')
    if matches['total'] == 0:
        return dict(result, status='device_not_found')
    if matches['total'] > 1:
        return dict(result, status='needs_path', candidates=[{'device_id': item['device_id'], 'path': item['path']}
                                                            for item in matches['devices']])
    device = matches['devices'][0]
    result['device'] = {'device_id': device['device_id'], 'path': device['path']}
    configurations = {item['id']: item for item in device['sensors']}
    identifiers = body.sensor_ids if body.sensor_ids is not None else sorted(configurations)
    if set(identifiers) - set(configurations):
        fail(422, 'sensor_not_on_selected_device')
    if not identifiers:
        return dict(result, status='no_sensors')
    if len(identifiers) > 100:
        fail(422, 'query_too_broad')
    selected = {identifier: configurations[identifier] for identifier in identifiers}
    values = latest_results(db, run, Latest(sensor_ids=identifiers, at=body.at,
                            stale_after_seconds=body.stale_after_seconds), compare=True, configurations=selected)
    keys = set()
    reference_count = 0
    for item in values['readings']:
        config = configurations[item['sensor_id']]
        association = config['sources']
        configuration = config['configuration_sources']
        reference_count += len(association) + len(configuration)
        for source in association + configuration:
            keys.add((source['sheet'], source['row']))
        item.update(unit=config['properties'].get('unit_name'),
                    parameter=config['properties'].get('instrument'),
                    source_refs={'association': association, 'configuration': configuration})
    if len(keys) > 200 or reference_count > 1000:
        fail(422, 'query_too_broad')
    records = [record for record in version.snapshot['source_records']
               if (record['source']['sheet'], record['source']['row']) in keys]
    if len(records) != len(keys):
        fail(503, 'graph_inconsistent')
    return dict(result, at=values['at'], readings=values['readings'], source_records=records)
