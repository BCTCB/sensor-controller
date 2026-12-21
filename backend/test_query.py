from copy import deepcopy
from datetime import timedelta
from io import BytesIO
import os

from openpyxl import Workbook
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db import SimulationSensor, utcnow
from backend.graph_store import GraphError, Neo4jStore, get_graph_store
from backend.main import app
from backend.test_graph import REAL_GRAPH, instantiate
from backend.test_simulation import ConfigurationStore
from backend.test_workflow import approved, draft, environment, published, workspace


def query_workbook(high=35):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Synthetic'
    ws.append(['场站', '机组位号', '辅助系统', '子模块', '设备名称', '仪表/传感器ID',
               '仪表名称', '信号类型', '单位', '量程（最小）', '量程（最大）', 'H'])
    for row in [
        ['Station', 'Unit', 'OilSystem', 'TankSection', 'OilTank', 'TEMP_DEMO', 'Oil temperature', '模拟量', '℃', 0, 100, high],
        ['Station', 'Unit', 'OilSystem', 'TankSection', 'OilTank', 'NO_READING', 'Spare temperature', '模拟量', '℃', 0, 100, high],
        ['Station', 'Unit', 'OilSystem', 'OtherSection', 'OilTank', 'OTHER_TEMP', 'Other temperature', '模拟量', '℃', 0, 100, 50],
        ['Station', 'Unit', 'OilSystem', None, 'EmptyModuleTank', 'TEMP_DEMO', 'Oil temperature', '模拟量', '℃', 0, 100, high],
    ]:
        ws.append(row)
    data = BytesIO()
    wb.save(data)
    wb.close()
    return data.getvalue()


class QueryStore(ConfigurationStore):
    def ontology(self, workspace_id, version_id):
        if self.failure:
            raise GraphError('neo4j_unavailable')
        return [item[3] for item in self.writes if item[:2] == (workspace_id, version_id)][-1]

    def paths(self, workspace_id, version_id, digest):
        return [{'device_id': node['id'], 'path': deepcopy(node['identity'])}
                for node in self.ontology(workspace_id, version_id)['instances'] if node['type'] == 'Device']

    def devices(self, workspace_id, version_id, digest, filters, offset, limit):
        ontology = self.ontology(workspace_id, version_id)
        nodes = {node['id']: node for node in ontology['instances']}
        devices = []
        for item in self.paths(workspace_id, version_id, digest):
            if any(filters.get(field) is not None and filters[field] != item['path'][index]
                   for field, index in [('system', 2), ('module', 3), ('device', 4)]):
                continue
            if filters.get('device_id') is not None and filters['device_id'] != item['device_id']:
                continue
            sensors = []
            for edge in ontology['relations']:
                if edge['type'] == 'HAS_SENSOR' and edge['source'] == item['device_id']:
                    sensor = nodes[edge['target']]
                    sensors.append({'id': sensor['identity'], 'entity_id': sensor['id'], 'properties': deepcopy(sensor['properties']),
                                    'sources': deepcopy(edge['sources']), 'configuration_sources': deepcopy(sensor['sources'])})
            devices.append(dict(item, sensors=sensors))
        return {'total': len(devices), 'devices': devices[offset:offset + limit]}


def publish_workbook(client, prefix, headers, high=35):
    response = client.post(prefix + '/imports', headers=headers, files={'file': ('query.xlsx', query_workbook(high))})
    assert response.status_code == 201, response.text
    return published(client, prefix, headers, approved(client, prefix, headers, draft(client, prefix, headers, response.json())))


@pytest.fixture
def demo(environment, monkeypatch):
    client, engine = environment
    if REAL_GRAPH:
        assert os.getenv('GRAPH_TEST_ISOLATED') == '1' and os.environ['POSTGRES_DB'].startswith(('sensor14check_', 'sensor15check_', 'sensor16check_'))
        store = Neo4jStore()
    else:
        store = QueryStore()
    monkeypatch.setitem(app.dependency_overrides, get_graph_store, lambda: store)
    prefix, headers = workspace(client)
    version = publish_workbook(client, prefix, headers)
    instantiate(client, prefix, headers, version)
    path = prefix + '/versions/' + version['id']
    run = client.post(path + '/simulation-runs', headers=headers, json={})
    assert run.status_code == 201, run.text
    yield client, engine, prefix, headers, version, run.json(), path, store
    if REAL_GRAPH:
        store.close()


def request_body(run, **extra):
    return {'run_id': run['id'], 'system': 'OilSystem', 'device': 'OilTank', 'sensor_ids': ['TEMP_DEMO'], **extra}


def test_demo_requires_path_then_combines_graph_configuration_reading_and_sources(demo):
    client, _, _, headers, version, run, path, _ = demo
    options = client.get(path + '/query-options', headers=headers)
    assert options.status_code == 200, options.text
    assert options.json()['systems'] == ['OilSystem']
    body = request_body(run)
    ambiguous = client.post(path + '/query', headers=headers, json=body)
    assert ambiguous.status_code == 200, ambiguous.text
    assert ambiguous.json()['status'] == 'needs_path' and ambiguous.json()['readings'] == []
    assert len(ambiguous.json()['candidates']) == 2
    device = next(item for item in ambiguous.json()['candidates'] if item['path'][3] == 'TankSection')
    body['device_id'] = device['device_id']
    empty = client.post(path + '/query', headers=headers, json=body).json()
    assert empty['readings'][0]['comparison']['status'] == 'no_reading'
    response = client.post(path + '/simulation-runs/' + run['id'] + '/readings', headers=headers,
                           json={'readings': [{'sensor_id': 'TEMP_DEMO', 'value': 38.2}]})
    assert response.status_code == 201, response.text
    body['sensor_ids'] = ['TEMP_DEMO', 'NO_READING']
    result = client.post(path + '/query', headers=headers, json=body).json()
    assert result['version_id'] == version['id'] and result['run_id'] == run['id']
    assert result['is_simulated'] and result['status'] == 'ok'
    measured, missing = result['readings']
    assert measured['reading']['value'] == 38.2 and measured['unit'] == '℃'
    assert measured['comparison']['thresholds']['H'] == 35
    assert measured['comparison']['level'] == 'H' and measured['comparison']['exceedance'] == 3.2
    assert missing['reading'] is None and missing['comparison']['status'] == 'no_reading'
    assert len(measured['source_refs']['configuration']) == 2
    assert len(measured['source_refs']['association']) == 1
    assert any(record['cells'].get('L2', {}).get('value') == 35 for record in result['source_records'])
    assert result['provenance']['source']['path'] == 'query.xlsx'


def test_query_version_switch_scopes_runs_and_old_version_remains_readable(demo):
    client, _, prefix, headers, first, old_run, old_path, _ = demo
    second = publish_workbook(client, prefix, headers, high=40)
    instantiate(client, prefix, headers, second)
    new_path = prefix + '/versions/' + second['id']
    new_run = client.post(new_path + '/simulation-runs', headers=headers, json={}).json()
    body = request_body(old_run, device='EmptyModuleTank')
    client.post(old_path + '/simulation-runs/' + old_run['id'] + '/readings', headers=headers,
                json={'readings': [{'sensor_id': 'TEMP_DEMO', 'value': 38.2}]})
    before = client.post(old_path + '/query', headers=headers, json=body).json()
    assert before['readings'][0]['comparison']['level'] == 'H'
    assert client.post(new_path + '/query', headers=headers, json=body).status_code == 404
    body['run_id'] = new_run['id']
    assert client.post(new_path + '/query', headers=headers, json=body).json()['readings'][0]['reading'] is None
    client.post(new_path + '/simulation-runs/' + new_run['id'] + '/readings', headers=headers,
                json={'readings': [{'sensor_id': 'TEMP_DEMO', 'value': 38.2}]})
    after = client.post(new_path + '/query', headers=headers, json=body).json()
    assert after['readings'][0]['comparison']['thresholds']['H'] == 40
    assert after['readings'][0]['comparison']['status'] == 'within_configured_limits'
    assert client.post(old_path + '/query', headers=headers, json=dict(body, run_id=old_run['id'])).json()['readings'][0]['comparison']['level'] == 'H'


def test_query_uses_exact_device_membership_scope_and_fixed_configuration(demo):
    client, engine, prefix, headers, version, run, path, _ = demo
    options = client.get(path + '/query-options', headers=headers).json()['devices']
    device = next(item for item in options if item['path'][3] == 'OtherSection')
    body = request_body(run, device_id=device['device_id'])
    assert client.post(path + '/query', headers=headers, json=body).status_code == 422
    other_prefix, other_headers = workspace(client)
    assert client.post(path + '/query', headers=other_headers, json=body).status_code == 403
    assert client.get(path.replace(prefix, other_prefix) + '/query-options', headers=other_headers).status_code == 404
    assert client.post(path + '/query', json=body).status_code == 401
    assert client.post(path + '/query', headers=headers, json=dict(body, expected_digest='wrong')).status_code == 409
    assert client.post(path + '/query', headers=headers, json=dict(body, sensor_ids=['TEMP_DEMO'] * 2)).status_code == 422
    assert client.post(path + '/query', headers=headers, json=dict(body, workspace_id='foreign')).status_code == 422
    with Session(engine) as db:
        config = db.scalar(select(SimulationSensor).where(SimulationSensor.run_id == run['id'], SimulationSensor.sensor_id == 'TEMP_DEMO'))
        config.properties = dict(config.properties, alarm_h=999)
        db.commit()
    body = request_body(run, device='EmptyModuleTank')
    response = client.post(path + '/query', headers=headers, json=body)
    assert response.status_code == 409 and response.json()['detail']['code'] == 'simulation_config_mismatch'


def test_query_no_result_future_bad_and_missing_are_explicit(demo):
    client, _, _, headers, _, run, path, _ = demo
    now = utcnow()
    body = request_body(run, device='EmptyModuleTank', at=now.isoformat())
    for value, quality, timestamp in [(0, 'good', now - timedelta(seconds=1)),
                                      (38.2, 'bad', now), (99, 'good', now + timedelta(days=1))]:
        response = client.post(path + '/simulation-runs/' + run['id'] + '/readings', headers=headers,
                               json={'readings': [{'sensor_id': 'TEMP_DEMO', 'value': value, 'quality': quality, 'observed_at': timestamp.isoformat()}]})
        assert response.status_code == 201
    result = client.post(path + '/query', headers=headers, json=body).json()
    assert result['readings'][0]['comparison']['status'] == 'reading_bad'
    assert result['readings'][0]['reading']['value'] == 38.2
    absent = client.post(path + '/query', headers=headers, json=dict(body, device='Absent')).json()
    assert absent['status'] == 'device_not_found' and absent['readings'] == []
