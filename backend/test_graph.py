from copy import deepcopy
from datetime import timedelta
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy.orm import Session

from backend.db import GraphMaterialization, utcnow
from backend.graph_api import finish_attempt
from backend.graph_store import GraphError, Neo4jStore, expected_counts, get_graph_store
from backend.main import app
from backend.test_workflow import approved, draft, environment, imported, published, workspace


REAL_GRAPH = os.getenv('RUN_GRAPH_DB_TESTS') == '1'


class StubStore:
    def __init__(self):
        self.failure = False
        self.writes = []
        self.reads = []

    def write(self, workspace_id, version_id, digest, ontology):
        if self.failure:
            raise GraphError('neo4j_unavailable')
        self.writes.append((workspace_id, version_id, digest, deepcopy(ontology)))
        return expected_counts(ontology)

    def verify(self, workspace_id, version_id, digest, counts=None):
        if self.failure:
            raise GraphError('neo4j_unavailable')

    def devices(self, workspace_id, version_id, digest, filters, offset, limit):
        self.reads.append((workspace_id, version_id, filters, offset, limit))
        return {'total': 0, 'devices': []}

    def sources(self, workspace_id, version_id, digest, sensor_id, device_id):
        self.reads.append((workspace_id, version_id, sensor_id, device_id))
        return []


@pytest.fixture
def store():
    if REAL_GRAPH:
        assert os.getenv('GRAPH_TEST_ISOLATED') == '1'
        assert os.environ['POSTGRES_DB'].startswith(('sensor14check_', 'sensor15check_', 'sensor16check_'))
        value = Neo4jStore()
        yield value
        value.close()
    else:
        value = StubStore()
        app.dependency_overrides[get_graph_store] = lambda: value
        yield value
        app.dependency_overrides.pop(get_graph_store, None)


def version(client, prefix, headers):
    return published(client, prefix, headers, approved(client, prefix, headers,
                     draft(client, prefix, headers, imported(client, prefix, headers))))


def instantiate(client, prefix, headers, value, status=200):
    response = client.post(prefix + '/versions/' + value['id'] + '/instantiate', headers=headers,
                           json={'expected_digest': value['digest']})
    assert response.status_code == status, response.text
    return response.json()


def test_only_published_versions_can_be_instantiated_and_selected(environment, store):
    client, _ = environment
    prefix, headers = workspace(client)
    batch = imported(client, prefix, headers)
    value = draft(client, prefix, headers, batch)
    response = client.post(prefix + '/versions/' + value['id'] + '/instantiate', headers=headers, json={})
    assert response.status_code == 404
    value = published(client, prefix, headers, approved(client, prefix, headers, value))
    state = client.get(prefix + '/versions/' + value['id'] + '/materialization', headers=headers).json()
    assert state['status'] == 'published' and not state['queryable']
    assert client.put(prefix + '/query-target', headers=headers,
                      json={'version_id': value['id'], 'expected_revision': 0}).status_code == 409
    first = instantiate(client, prefix, headers, value)
    second = instantiate(client, prefix, headers, value)
    assert first['counts'] == second['counts']
    assert second['attempts'] == 2 and second['status'] == 'succeeded'
    assert second['counts']['device_count'] == 3
    assert second['counts']['associated_device_count'] == 2
    assert second['counts']['sensor_count'] == 1
    assert second['counts']['has_sensor_count'] == 2
    target = client.put(prefix + '/query-target', headers=headers,
                        json={'version_id': value['id'], 'expected_revision': 0})
    assert target.status_code == 200 and target.json()['revision'] == 1
    assert client.put(prefix + '/query-target', headers=headers,
                      json={'version_id': value['id'], 'expected_revision': 0}).status_code == 409


def test_failed_attempt_can_retry_and_existing_success_is_still_queryable(environment, monkeypatch):
    store = StubStore()
    monkeypatch.setitem(app.dependency_overrides, get_graph_store, lambda: store)
    client, _ = environment
    prefix, headers = workspace(client)
    value = version(client, prefix, headers)
    store.failure = True
    instantiate(client, prefix, headers, value, 503)
    state = client.get(prefix + '/versions/' + value['id'] + '/materialization', headers=headers).json()
    assert state['status'] == 'failed' and not state['queryable']
    assert state['last_error'] == 'neo4j_unavailable'
    store.failure = False
    instantiate(client, prefix, headers, value)
    store.failure = True
    instantiate(client, prefix, headers, value, 503)
    state = client.get(prefix + '/versions/' + value['id'] + '/materialization', headers=headers).json()
    assert state['status'] == 'failed' and state['queryable']
    assert client.put(prefix + '/query-target', headers=headers,
                      json={'version_id': value['id'], 'expected_revision': 0}).status_code == 409
    store.failure = False
    assert instantiate(client, prefix, headers, value)['status'] == 'succeeded'


def test_claim_lease_and_attempt_fence(environment, store):
    client, engine = environment
    prefix, headers = workspace(client)
    value = version(client, prefix, headers)
    with Session(engine) as session:
        state = session.get(GraphMaterialization, value['id'])
        state.status, state.attempt_id, state.started_at, state.attempts = 'instantiating', 'old-worker', utcnow(), 1
        session.commit()
    assert client.post(prefix + '/versions/' + value['id'] + '/instantiate', headers=headers, json={}).status_code == 409
    with Session(engine) as session:
        state = session.get(GraphMaterialization, value['id'])
        state.started_at = utcnow() - timedelta(minutes=10)
        session.commit()
    assert instantiate(client, prefix, headers, value)['status'] == 'succeeded'
    with Session(engine) as session:
        assert not finish_attempt(session, value['id'], 'old-worker', error='stale_failure')
        session.commit()
    state = client.get(prefix + '/versions/' + value['id'] + '/materialization', headers=headers).json()
    assert state['status'] == 'succeeded' and state['last_error'] is None


def test_graph_routes_enforce_workspace_scope_and_parameter_limits(environment, store):
    client, _ = environment
    first, auth_first = workspace(client)
    second, auth_second = workspace(client)
    value = version(client, first, auth_first)
    instantiate(client, first, auth_first, value)
    for suffix in ['/versions/' + value['id'] + '/materialization', '/versions/' + value['id'] + '/graph/devices',
                   '/versions/' + value['id'] + '/graph/sources?sensor_id=Sensor_A']:
        assert client.get(second + suffix, headers=auth_second).status_code == 404
        assert client.get(first + suffix, headers=auth_second).status_code == 403
        assert client.get(first + suffix).status_code == 401
    assert client.get(first + '/graph/devices', headers=auth_first).status_code == 409
    assert client.get(first + '/graph/devices?version_id=' + value['id'], headers=auth_first).status_code == 422
    assert client.get(first + '/versions/' + value['id'] + '/graph/devices?limit=1001', headers=auth_first).status_code == 422
    assert client.get(first + '/versions/' + value['id'] + '/graph/devices?module=Section&module_is_null=true', headers=auth_first).status_code == 422
    assert client.get(first + '/versions/' + value['id'] + '/graph/sources', headers=auth_first).status_code == 422
    response = client.post(first + '/versions/' + value['id'] + '/instantiate', headers=auth_first,
                           json={'expected_digest': 'wrong'})
    assert response.status_code == 409


@pytest.mark.skipif(not REAL_GRAPH, reason='requires isolated real Neo4j and PostgreSQL')
def test_real_graph_filters_sharing_sources_and_old_versions(environment, store):
    client, _ = environment
    prefix, headers = workspace(client)
    first = version(client, prefix, headers)
    instantiate(client, prefix, headers, first)
    instantiate(client, prefix, headers, first)
    base = prefix + '/versions/' + first['id'] + '/graph'
    result = client.get(base + '/devices?device=Device', headers=headers).json()
    assert result['total'] == 2
    assert len({tuple(item['path']) for item in result['devices']}) == 2
    assert all(item['sensors'][0]['id'] == 'Sensor_A' for item in result['devices'])
    assert all(item['sensors'][0]['properties']['alarm_h'] == 0 for item in result['devices'])
    assert client.get(base + '/devices?module_is_null=true', headers=headers).json()['total'] == 2
    assert client.get(base + '/devices?module=Section', headers=headers).json()['total'] == 1
    assert client.get(base + '/devices?system=System', headers=headers).json()['total'] == 2
    source = client.get(base + '/sources?sensor_id=Sensor_A', headers=headers).json()
    assert source['total'] == 3
    assert source['records'][0]['cells']['H2']['value'] == 0
    unlinked = client.get(base + '/devices?device=NoSensorDevice', headers=headers).json()['devices'][0]
    assert unlinked['sensors'] == []
    assert client.get(base + '/sources?device_id=' + unlinked['device_id'], headers=headers).json()['total'] == 1
    batch = imported(client, prefix, headers)
    batch = client.put(prefix + '/imports/' + batch['id'] + '/mapping', headers=headers, json={
        'expected_revision': batch['revision'], 'sheet_mappings': {'Synthetic': {'columns': {'8': 'range_max'}}}}).json()
    second = published(client, prefix, headers, approved(client, prefix, headers, draft(client, prefix, headers, batch)))
    instantiate(client, prefix, headers, second)
    assert store.counts(prefix.rsplit('/', 1)[-1], first['id']) == store.counts(prefix.rsplit('/', 1)[-1], second['id'])
    assert client.get(base + '/devices?device=Device', headers=headers).json() == result
    assert client.put(prefix + '/query-target', headers=headers, json={
        'version_id': first['id'], 'expected_revision': 0}).status_code == 200
    assert client.put(prefix + '/query-target', headers=headers, json={
        'version_id': second['id'], 'expected_revision': 1}).status_code == 200
    current = client.get(prefix + '/graph/devices?device=Device', headers=headers).json()
    assert current['version_id'] == second['id']
    assert current['devices'][0]['sensors'][0]['properties']['range_max'] == 0
    assert 'alarm_h' not in current['devices'][0]['sensors'][0]['properties']


@pytest.mark.skipif(not REAL_GRAPH, reason='requires a real Neo4j transaction')
def test_graph_failure_rolls_back_all_batches_and_retries(environment, store, monkeypatch):
    client, _ = environment
    prefix, headers = workspace(client)
    value = version(client, prefix, headers)
    original = Neo4jStore._merge_relations
    def broken(*args, **kwargs):
        raise RuntimeError('synthetic failure after nodes')
    monkeypatch.setattr(Neo4jStore, '_merge_relations', broken)
    instantiate(client, prefix, headers, value, 503)
    counts = store.counts(prefix.rsplit('/', 1)[-1], value['id'])
    assert counts['entity_count'] == 0 and counts['has_sensor_count'] == 0
    monkeypatch.setattr(Neo4jStore, '_merge_relations', original)
    assert instantiate(client, prefix, headers, value)['status'] == 'succeeded'


@pytest.mark.skipif(not REAL_GRAPH, reason='requires PostgreSQL claim locks and real Neo4j')
def test_concurrent_instantiation_claim_is_rejected(environment, store, monkeypatch):
    client, _ = environment
    prefix, headers = workspace(client)
    value = version(client, prefix, headers)
    entered, release = Event(), Event()
    original = Neo4jStore.write
    def paused(self, *args):
        entered.set()
        assert release.wait(10)
        return original(self, *args)
    monkeypatch.setattr(Neo4jStore, 'write', paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(instantiate, client, prefix, headers, value)
        try:
            assert entered.wait(10)
            assert client.post(prefix + '/versions/' + value['id'] + '/instantiate', headers=headers, json={}).status_code == 409
        finally:
            release.set()
        assert first.result()['status'] == 'succeeded'
