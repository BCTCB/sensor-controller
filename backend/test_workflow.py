from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import os
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.db import Base, ImportBatch, get_session
from backend.main import app, postgres_url


REAL_POSTGRES = os.getenv('RUN_WORKFLOW_DB_TESTS') == '1'


@pytest.fixture
def environment(tmp_path, monkeypatch):
    monkeypatch.setenv('UPLOAD_DIR', str(tmp_path / 'uploads'))
    if REAL_POSTGRES:
        assert os.getenv('WORKFLOW_TEST_ISOLATED') == '1'
        assert os.environ['POSTGRES_DB'].startswith(('sensor13check_', 'sensor14check_', 'sensor15check_', 'sensor16check_'))
        engine = create_engine(postgres_url(), hide_parameters=True)
    else:
        engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        @event.listens_for(engine, 'connect')
        def foreign_keys(connection, record):
            connection.execute('PRAGMA foreign_keys=ON')
        Base.metadata.create_all(engine)
    def session():
        with Session(engine, expire_on_commit=False) as value:
            yield value
    app.dependency_overrides[get_session] = session
    with TestClient(app) as client:
        yield client, engine
    app.dependency_overrides.clear()
    engine.dispose()


def synthetic(conflict=True):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Synthetic'
    ws.append(['场站', '机组位号', '辅助系统', '子模块', '设备名称', '仪表/传感器ID', '单位', 'H'])
    ws.append(['Station', 'Unit', 'System', None, 'Device', 'Sensor_A', 'C', 0])
    if conflict:
        ws.append(['Station', 'Unit', 'System', None, 'Device', 'Sensor_A', 'C', 10])
    ws.append(['Station', 'Unit', 'OtherSystem', 'Section', 'Device', 'Sensor_A', 'C', 0])
    ws.append(['Station', 'Unit', 'System', None, 'NoSensorDevice', None, None, None])
    data = BytesIO()
    wb.save(data)
    wb.close()
    return data.getvalue()


def workspace(client):
    response = client.post('/api/workspaces', json={'name': 'Synthetic workspace'})
    assert response.status_code == 201, response.text
    info = response.json()
    return '/api/workspaces/' + info['id'], {'Authorization': 'Bearer ' + info['access_token']}


def imported(client, prefix, headers, conflict=True):
    response = client.post(prefix + '/imports', headers=headers,
                           files={'file': ('synthetic.xlsx', synthetic(conflict), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')})
    assert response.status_code == 201, response.text
    return response.json()


def draft(client, prefix, headers, batch):
    response = client.post(prefix + '/imports/' + batch['id'] + '/drafts', headers=headers,
                           json={'expected_revision': batch['revision']})
    assert response.status_code == 201, response.text
    return response.json()


def resolved(client, prefix, headers, value):
    choices = [{'conflict_id': conflict['id'], 'variant_index': 0, 'reason': 'Choose synthetic zero boundary'}
               for conflict in value['conflicts']]
    if choices:
        response = client.put(prefix + '/drafts/' + value['id'] + '/resolutions', headers=headers,
                              json={'expected_revision': value['revision'], 'resolutions': choices})
        assert response.status_code == 200, response.text
        value = response.json()
    return value


def approved(client, prefix, headers, value):
    value = resolved(client, prefix, headers, value)
    response = client.post(prefix + '/drafts/' + value['id'] + '/review', headers=headers,
                           json={'expected_revision': value['revision'], 'decision': 'approve',
                                 'reviewer': 'Synthetic reviewer', 'note': 'Verified sources'})
    assert response.status_code == 200, response.text
    return response.json()


def published(client, prefix, headers, value):
    response = client.post(prefix + '/drafts/' + value['id'] + '/publish', headers=headers,
                           json={'expected_revision': value['revision']})
    assert response.status_code == 201, response.text
    return response.json()


def test_upload_preview_type_rules_and_source_retention(environment):
    client, _ = environment
    prefix, headers = workspace(client)
    batch = imported(client, prefix, headers)
    assert batch['summary']['path_count'] == 3
    assert batch['summary']['associated_path_count'] == 2
    preview = client.get(prefix + '/imports/' + batch['id'] + '/preview', headers=headers).json()
    assert preview['total'] == 4
    assert preview['records'][0]['cells']['H2']['value'] == 0
    value = draft(client, prefix, headers, batch)
    ontology = value['ontology']
    assert {item['name'] for item in ontology['types']} == {'Station', 'Unit', 'System', 'Module', 'Device', 'Sensor'}
    nodes = {item['id']: item for item in ontology['instances']}
    assert sum(node['type'] == 'Device' for node in nodes.values()) == 3
    assert sum(node['type'] == 'Sensor' for node in nodes.values()) == 1
    assert any(edge['type'] == 'CONTAINS' and nodes[edge['source']]['type'] == 'System'
               and nodes[edge['target']]['type'] == 'Device' for edge in ontology['relations'])
    assert all(edge['sources'] for edge in ontology['relations'])
    assert len(value['conflicts']) == 1


def test_review_and_conflicts_block_publication(environment):
    client, _ = environment
    prefix, headers = workspace(client)
    value = draft(client, prefix, headers, imported(client, prefix, headers))
    url = prefix + '/drafts/' + value['id']
    assert client.post(url + '/publish', headers=headers, json={'expected_revision': value['revision']}).status_code == 409
    assert client.post(url + '/review', headers=headers, json={
        'expected_revision': value['revision'], 'decision': 'approve', 'reviewer': 'Reviewer'}).status_code == 409
    value = resolved(client, prefix, headers, value)
    assert client.post(url + '/publish', headers=headers, json={'expected_revision': value['revision']}).status_code == 409
    value = approved(client, prefix, headers, value)
    version = published(client, prefix, headers, value)
    assert version['number'] == 1
    sensor = next(item for item in version['snapshot']['ontology']['instances'] if item['type'] == 'Sensor')
    assert sensor['properties']['alarm_h'] == 0
    sources = client.get(prefix + '/versions/' + version['id'] + '/sources', headers=headers).json()
    assert sources['total'] == 4
    assert sources['records'][0]['cells']['H2']['value'] == 0


def test_mapping_invalidates_review_recompute_and_history_is_immutable(environment):
    client, _ = environment
    prefix, headers = workspace(client)
    batch = imported(client, prefix, headers)
    value = approved(client, prefix, headers, draft(client, prefix, headers, batch))
    first = published(client, prefix, headers, value)
    assert first['snapshot']['conflicts'][0]['field'] == 'alarm_h'
    assert first['snapshot']['conflicts'][0]['variants'][0]['value'] == 0
    old = client.get(prefix + '/versions/' + first['id'], headers=headers).json()
    response = client.put(prefix + '/imports/' + batch['id'] + '/mapping', headers=headers, json={
        'expected_revision': batch['revision'], 'sheet_mappings': {'Synthetic': {'columns': {'8': 'range_max'}}}})
    assert response.status_code == 200, response.text
    value = client.get(prefix + '/drafts/' + value['id'], headers=headers).json()
    assert value['stale'] and value['approval'] is None
    assert client.post(prefix + '/drafts/' + value['id'] + '/publish', headers=headers,
                       json={'expected_revision': value['revision']}).status_code == 409
    response = client.post(prefix + '/drafts/' + value['id'] + '/recompute', headers=headers,
                           json={'expected_revision': value['revision']})
    assert response.status_code == 200, response.text
    value = response.json()
    assert not value['stale'] and value['approval'] is None and value['resolutions'] == {}
    value = approved(client, prefix, headers, value)
    second = published(client, prefix, headers, value)
    assert second['number'] == 2 and second['digest'] != first['digest']
    assert second['snapshot']['conflicts'][0]['field'] == 'range_max'
    assert client.get(prefix + '/versions/' + first['id'], headers=headers).json() == old
    events = client.get(prefix + '/drafts/' + value['id'] + '/events', headers=headers).json()['events']
    assert {'mapping_invalidated', 'recomputed', 'approved', 'published'} <= {entry['action'] for entry in events}
    assert client.put(prefix + '/versions/' + first['id'], headers=headers, json={}).status_code == 405
    assert client.delete(prefix + '/versions/' + first['id'], headers=headers).status_code == 405


def test_return_resolution_change_and_stale_requests(environment):
    client, _ = environment
    prefix, headers = workspace(client)
    value = approved(client, prefix, headers, draft(client, prefix, headers, imported(client, prefix, headers)))
    url = prefix + '/drafts/' + value['id']
    old_revision = value['revision']
    response = client.post(url + '/review', headers=headers, json={
        'expected_revision': old_revision, 'decision': 'return', 'reviewer': 'Reviewer', 'note': 'Revise selection'})
    assert response.status_code == 200
    value = response.json()
    assert value['status'] == 'returned' and value['approval'] is None
    assert client.post(url + '/review', headers=headers, json={
        'expected_revision': old_revision, 'decision': 'approve', 'reviewer': 'Reviewer'}).status_code == 409
    value = approved(client, prefix, headers, value)
    conflict = value['conflicts'][0]
    response = client.put(url + '/resolutions', headers=headers, json={'expected_revision': value['revision'],
        'resolutions': [{'conflict_id': conflict['id'], 'variant_index': 1, 'reason': 'Explicit changed choice'}]})
    assert response.status_code == 200
    assert response.json()['approval'] is None
    assert response.json()['status'] == 'draft'


def test_workspace_capabilities_and_all_resource_reads_are_scoped(environment):
    client, _ = environment
    first, auth_first = workspace(client)
    second, auth_second = workspace(client)
    batch = imported(client, first, auth_first)
    value = approved(client, first, auth_first, draft(client, first, auth_first, batch))
    version = published(client, first, auth_first, value)
    for suffix in ['/imports/' + batch['id'], '/imports/' + batch['id'] + '/preview', '/imports/' + batch['id'] + '/events',
                   '/drafts/' + value['id'], '/drafts/' + value['id'] + '/events',
                   '/versions/' + version['id'], '/versions/' + version['id'] + '/sources']:
        assert client.get(second + suffix, headers=auth_second).status_code == 404
        assert client.get(first + suffix, headers=auth_second).status_code == 403
        assert client.get(first + suffix).status_code == 401
    assert client.get(second + '/versions', headers=auth_second).json()['versions'] == []
    assert client.post(second + '/drafts/' + value['id'] + '/publish', headers=auth_second,
                       json={'expected_revision': value['revision']}).status_code == 404


def test_invalid_upload_mapping_and_conflict_choices_are_atomic(environment):
    client, _ = environment
    prefix, headers = workspace(client)
    for name, content in [('empty.xlsx', b''), ('bad.xlsx', b'not a workbook'), ('bad.txt', b'wrong')]:
        assert client.post(prefix + '/imports', headers=headers, files={'file': (name, content)}).status_code == 422
    assert client.get(prefix + '/imports', headers=headers).json()['imports'] == []
    batch = imported(client, prefix, headers)
    value = approved(client, prefix, headers, draft(client, prefix, headers, batch))
    response = client.put(prefix + '/imports/' + batch['id'] + '/mapping', headers=headers, json={
        'expected_revision': batch['revision'], 'sheet_mappings': {'Synthetic': {'columns': {'8': 'not_a_field'}}}})
    assert response.status_code == 422
    unchanged = client.get(prefix + '/drafts/' + value['id'], headers=headers).json()
    assert unchanged['approval'] == value['approval']
    response = client.put(prefix + '/drafts/' + value['id'] + '/resolutions', headers=headers, json={
        'expected_revision': value['revision'], 'resolutions': [
            {'conflict_id': value['conflicts'][0]['id'], 'variant_index': 999, 'reason': 'Invalid choice'}]})
    assert response.status_code == 422


def test_parse_errors_block_review_and_repeated_publish_preserves_first(environment):
    client, _ = environment
    prefix, headers = workspace(client)
    batch = imported(client, prefix, headers, conflict=False)
    value = approved(client, prefix, headers, draft(client, prefix, headers, batch))
    first = published(client, prefix, headers, value)
    second = published(client, prefix, headers, value)
    assert second['number'] == 2
    assert first['snapshot'] == second['snapshot']
    assert first['digest'] == second['digest']
    response = client.put(prefix + '/imports/' + batch['id'] + '/mapping', headers=headers, json={
        'expected_revision': batch['revision'], 'sheet_mappings': {'Synthetic': {'columns': {'6': None}}}})
    assert response.status_code == 200
    value = draft(client, prefix, headers, response.json())
    assert value['blockers']
    assert client.post(prefix + '/drafts/' + value['id'] + '/review', headers=headers, json={
        'expected_revision': value['revision'], 'decision': 'approve', 'reviewer': 'Reviewer'}).status_code == 409


def test_changed_source_file_cannot_be_remapped_or_published(environment):
    client, engine = environment
    prefix, headers = workspace(client)
    batch = imported(client, prefix, headers)
    value = approved(client, prefix, headers, draft(client, prefix, headers, batch))
    with Session(engine) as session:
        key = session.get(ImportBatch, batch['id']).storage_key
    (Path(os.environ['UPLOAD_DIR']) / key).write_bytes(synthetic(conflict=False))
    response = client.put(prefix + '/imports/' + batch['id'] + '/mapping', headers=headers, json={
        'expected_revision': batch['revision'], 'sheet_mappings': {}})
    assert response.status_code == 409 and response.json()['detail']['code'] == 'source_integrity_changed'
    response = client.post(prefix + '/drafts/' + value['id'] + '/publish', headers=headers,
                           json={'expected_revision': value['revision']})
    assert response.status_code == 409 and response.json()['detail']['code'] == 'source_integrity_changed'


def test_descriptive_conflicts_can_retain_all_candidates_but_numeric_conflicts_cannot(environment):
    client, _ = environment
    prefix, headers = workspace(client)
    wb = load_workbook(BytesIO(synthetic()))
    ws = wb.active
    ws['I1'], ws['I2'], ws['I3'] = '设备功能', 'First description', 'Second description'
    data = BytesIO()
    wb.save(data)
    wb.close()
    batch = client.post(prefix + '/imports', headers=headers,
                        files={'file': ('descriptions.xlsx', data.getvalue())}).json()
    value = draft(client, prefix, headers, batch)
    url = prefix + '/drafts/' + value['id']
    numeric = next(item for item in value['conflicts'] if item['field'] == 'alarm_h')
    assert client.put(url + '/resolutions', headers=headers, json={'expected_revision': value['revision'],
        'resolutions': [{'conflict_id': numeric['id'], 'strategy': 'retain_all', 'reason': 'Not a valid numeric resolution'}]}).status_code == 422
    choices = [{'conflict_id': item['id'], 'strategy': 'retain_all' if item['field'] == 'device_function' else 'select',
                'variant_index': None if item['field'] == 'device_function' else 0,
                'reason': 'Keep all descriptive candidates; select synthetic numeric zero'} for item in value['conflicts']]
    value = client.put(url + '/resolutions', headers=headers,
                        json={'expected_revision': value['revision'], 'resolutions': choices}).json()
    value = client.post(url + '/review', headers=headers, json={'expected_revision': value['revision'],
                        'decision': 'approve', 'reviewer': 'Synthetic reviewer'}).json()
    result = published(client, prefix, headers, value)
    device = next(node for node in result['snapshot']['ontology']['instances']
                  if node['type'] == 'Device' and node['identity'][2] == 'System' and node['name'] == 'Device')
    assert device['properties']['device_function'] == ['First description', 'Second description']


@pytest.mark.skipif(not REAL_POSTGRES, reason='requires isolated migrated PostgreSQL')
def test_postgres_rejects_published_snapshot_updates_and_deletes(environment):
    client, engine = environment
    prefix, headers = workspace(client)
    value = approved(client, prefix, headers, draft(client, prefix, headers, imported(client, prefix, headers)))
    version = published(client, prefix, headers, value)
    for sql in ('UPDATE published_versions SET digest = :digest WHERE id = :id',
                'DELETE FROM published_versions WHERE id = :id'):
        with pytest.raises(DBAPIError), engine.begin() as connection:
            connection.execute(text(sql), {'id': version['id'], 'digest': 'changed'})
    assert client.get(prefix + '/versions/' + version['id'], headers=headers).json()['digest'] == version['digest']


@pytest.mark.skipif(not REAL_POSTGRES, reason='requires PostgreSQL row locks')
def test_concurrent_publication_numbers_are_serialized(environment):
    client, _ = environment
    prefix, headers = workspace(client)
    value = approved(client, prefix, headers, draft(client, prefix, headers, imported(client, prefix, headers)))
    with ThreadPoolExecutor(max_workers=2) as pool:
        versions = list(pool.map(lambda _: published(client, prefix, headers, value), range(2)))
    assert sorted(item['number'] for item in versions) == [1, 2]
