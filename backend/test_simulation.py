from datetime import datetime, timedelta, timezone
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from io import BytesIO
import os

from openpyxl import Workbook
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from backend.db import SimulationReading, SimulationRun, utcnow
from backend.graph_store import Neo4jStore, get_graph_store
from backend.main import app
from backend.simulation import aware, compare_value, generate_value, switch_states, tick_run
from backend.test_graph import REAL_GRAPH, StubStore, instantiate, version as workflow_version
from backend.test_workflow import approved, draft, environment, published, workspace


ANALOG = {'signal_type': '模拟量', 'range_min': 0, 'range_max': 100, 'unit_name': 'C',
          'alarm_ll': 10, 'alarm_l': 20, 'alarm_h': 80, 'alarm_hh': 90}
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
REAL_SIMULATION = os.getenv('RUN_SIMULATION_DB_TESTS') == '1'


def test_seeded_generation_preserves_range_zero_and_missing_configuration():
    first = generate_value('Analog', ANALOG, 123, 0)
    assert first == generate_value('Analog', ANALOG, 123, 0)
    assert first['quality'] == 'good' and Decimal(0) <= first['value'] <= Decimal(100)
    assert first != generate_value('Analog', ANALOG, 123, 1)
    assert generate_value('Zero', dict(ANALOG, range_max=0), 123, 0)['value'] == 0
    missing = generate_value('Missing', {'signal_type': '模拟量'}, 123, 0)
    assert missing['value'] is None and missing['quality'] == 'config_missing'
    invalid = generate_value('Bad', dict(ANALOG, range_min=101), 123, 0)
    assert invalid['value'] is None and invalid['quality'] == 'config_invalid'
    assert generate_value('Unknown', {}, 123, 0)['quality'] == 'config_missing'


def test_switch_logic_is_explicit_and_selected_for_the_requested_sensor():
    properties = {'signal_type': '开关量', 'switch_logic': 'A：0=关闭，1=开启；B：0=低，1=高'}
    assert switch_states('A', properties) == {0: '关闭', 1: '开启'}
    assert switch_states('B', properties) == {0: '低', 1: '高'}
    assert switch_states('Other', properties) is None
    for tick in range(10):
        value = generate_value('A', properties, 7, tick)
        assert value['quality'] == 'good' and value['value'] in (0, 1)
    assert generate_value('A', {'signal_type': '开关量', 'switch_logic': '自动调节'}, 7, 0)['quality'] == 'config_missing'


@pytest.mark.parametrize(('value', 'level', 'excess'), [(5, 'LL', 5), (15, 'L', 5), (85, 'H', 5), (95, 'HH', 5)])
def test_four_threshold_levels(value, level, excess):
    result = compare_value('Analog', ANALOG, Decimal(value), 'good', False, 'exclusive')
    assert result['status'] == 'exceeded' and result['level'] == level
    assert result['exceedance'] == excess


@pytest.mark.parametrize(('value', 'level'), [(10, 'LL'), (20, 'L'), (80, 'H'), (90, 'HH')])
def test_configurable_threshold_boundary(value, level):
    inclusive = compare_value('Analog', ANALOG, Decimal(value), 'good', False, 'inclusive')
    assert inclusive['level'] == level and inclusive['exceedance'] == 0
    exclusive = compare_value('Analog', ANALOG, Decimal(value), 'good', False, 'exclusive')
    assert exclusive['level'] != level


def test_zero_missing_thresholds_bad_quality_staleness_and_switches():
    zero = compare_value('Zero', {'signal_type': '模拟量', 'alarm_h': 0}, Decimal(0), 'good', False, 'exclusive')
    assert zero['status'] == 'within_configured_limits' and zero['thresholds']['H'] == 0
    assert zero['missing_thresholds'] == ['LL', 'L', 'HH']
    assert compare_value('A', {'signal_type': '模拟量'}, Decimal(0), 'good', False, 'exclusive')['status'] == 'thresholds_missing'
    assert compare_value('A', ANALOG, Decimal(95), 'bad', False, 'exclusive')['status'] == 'reading_bad'
    assert compare_value('A', ANALOG, Decimal(95), 'good', True, 'exclusive')['status'] == 'stale'
    assert compare_value('A', ANALOG, None, 'missing', False, 'exclusive')['status'] == 'reading_missing'
    assert compare_value('A', dict(ANALOG, alarm_l=91), Decimal(50), 'good', False, 'exclusive')['status'] == 'configuration_invalid'
    switch = {'signal_type': '开关量', 'switch_logic': '0=关闭，1=开启', 'alarm_h': 0}
    result = compare_value('A', switch, Decimal(1), 'good', False, 'exclusive')
    assert result['status'] == 'switch_state' and result['state_label'] == '开启'
    assert result['thresholds'] is None and result['level'] is None


def simulation_workbook():
    wb = Workbook()
    ws = wb.active
    ws.title = 'Synthetic'
    ws.append(['场站', '机组位号', '辅助系统', '子模块', '设备名称', '仪表/传感器ID',
               '信号类型', '单位', '量程（最小）', '量程（最大）', 'LL', 'L', 'H', 'HH', '开关量逻辑'])
    configurations = {
        'Analog': ANALOG,
        'Zero': dict(ANALOG, range_max=0, alarm_ll=None, alarm_l=None, alarm_h=0, alarm_hh=None),
        'Switch': {'signal_type': '开关量', 'switch_logic': '0=关闭，1=开启'},
        'NoRange': {'signal_type': '模拟量', 'alarm_h': 35},
        'NoThreshold': {'signal_type': '模拟量', 'range_min': 0, 'range_max': 10},
        'NoLogic': {'signal_type': '开关量'},
        'Unknown': {},
    }
    for identifier, props in configurations.items():
        ws.append(['Station', 'Unit', 'System', None, 'Device', identifier] +
                  [props.get(key) for key in ('signal_type', 'unit_name', 'range_min', 'range_max',
                                            'alarm_ll', 'alarm_l', 'alarm_h', 'alarm_hh', 'switch_logic')])
    data = BytesIO()
    wb.save(data)
    wb.close()
    return data.getvalue()


class ConfigurationStore(StubStore):
    def sensors(self, workspace_id, version_id, digest):
        matches = [item for item in self.writes if item[:2] == (workspace_id, version_id)]
        assert matches
        return [{'sensor_id': item['identity'], 'entity_id': item['id'], 'properties': deepcopy(item['properties']),
                 'sources': deepcopy(item['sources'])} for item in matches[-1][3]['instances'] if item['type'] == 'Sensor']


@pytest.fixture
def runtime(environment, monkeypatch):
    client, engine = environment
    if REAL_GRAPH:
        assert os.getenv('GRAPH_TEST_ISOLATED') == '1' and os.environ['POSTGRES_DB'].startswith(('sensor14check_', 'sensor15check_', 'sensor16check_'))
        store = Neo4jStore()
    else:
        store = ConfigurationStore()
    monkeypatch.setitem(app.dependency_overrides, get_graph_store, lambda: store)
    prefix, headers = workspace(client)
    response = client.post(prefix + '/imports', headers=headers, files={'file': ('simulation.xlsx', simulation_workbook())})
    assert response.status_code == 201, response.text
    value = published(client, prefix, headers, approved(client, prefix, headers, draft(client, prefix, headers, response.json())))
    instantiate(client, prefix, headers, value)
    version_path = prefix + '/versions/' + value['id']
    response = client.post(version_path + '/simulation-runs', headers=headers, json={'seed': 42})
    assert response.status_code == 201, response.text
    run = response.json()
    assert run['interval_seconds'] == 5 and run['sensor_count'] == 7 and run['is_simulated']
    yield client, engine, prefix, headers, value, run, version_path + '/simulation-runs/' + run['id']
    if REAL_GRAPH:
        store.close()


def inject(client, base, headers, records, status=201):
    response = client.post(base + '/readings', headers=headers, json={'readings': records})
    assert response.status_code == status, response.text
    return response.json()


def sample(sensor_id, value, when=NOW, quality='good'):
    return {'sensor_id': sensor_id, 'value': value, 'observed_at': when.isoformat(), 'quality': quality}


def test_latest_is_per_sensor_cutoff_ties_future_and_bad_quality(runtime):
    client, _, _, headers, _, _, base = runtime
    records = [sample('Analog', 50, NOW - timedelta(seconds=1)), sample('Analog', 95, NOW, 'bad'),
               sample('Analog', 999, NOW + timedelta(seconds=1)), sample('Zero', 0), sample('Zero', 1)]
    injected = inject(client, base, headers, records)['readings']
    response = client.post(base + '/readings/compare', headers=headers,
                           json={'sensor_ids': ['Analog', 'Zero', 'NoRange'], 'at': NOW.isoformat()})
    assert response.status_code == 200, response.text
    readings = response.json()['readings']
    assert readings[0]['reading']['value'] == 95 and not readings[0]['usable']
    assert readings[0]['comparison']['status'] == 'reading_bad'
    assert readings[1]['reading']['value'] == 1 and readings[1]['reading']['id'] == injected[-1]['id']
    assert readings[1]['comparison']['level'] == 'H'
    assert readings[2]['reading'] is None and readings[2]['comparison']['status'] == 'no_reading'
    older = client.post(base + '/readings/latest', headers=headers,
                        json={'sensor_ids': ['Analog', 'Zero'], 'at': (NOW - timedelta(seconds=1)).isoformat()}).json()['readings']
    assert older[0]['reading']['value'] == 50 and older[1]['reading'] is None


def test_history_includes_zero_null_and_bounded_staleness(runtime):
    client, _, _, headers, _, _, base = runtime
    inject(client, base, headers, [sample('Analog', 0), sample('Analog', None, NOW + timedelta(seconds=1), 'missing')])
    query = {'sensor_ids': ['Analog'], 'at': (NOW + timedelta(seconds=15)).isoformat(), 'stale_after_seconds': 15}
    assert not client.post(base + '/readings/latest', headers=headers, json=query).json()['readings'][0]['usable']
    query['at'] = NOW.isoformat()
    query['stale_after_seconds'] = 0
    zero = client.post(base + '/readings/latest', headers=headers, json=query).json()['readings'][0]
    assert zero['usable'] and zero['reading']['value'] == 0
    query['at'] = (NOW + timedelta(seconds=30)).isoformat()
    assert client.post(base + '/readings/compare', headers=headers, json=query).json()['readings'][0]['comparison']['status'] == 'reading_missing'
    inject(client, base, headers, [sample('Zero', 0)])
    query['sensor_ids'], query['stale_after_seconds'], query['at'] = ['Zero'], 15, (NOW + timedelta(seconds=15)).isoformat()
    assert not client.post(base + '/readings/latest', headers=headers, json=query).json()['readings'][0]['stale']
    query['at'] = (NOW + timedelta(seconds=15, microseconds=1)).isoformat()
    assert client.post(base + '/readings/compare', headers=headers, json=query).json()['readings'][0]['comparison']['status'] == 'stale'
    window = {'sensor_id': 'Analog', 'start': NOW.isoformat(), 'end': (NOW + timedelta(seconds=1)).isoformat(), 'limit': 1}
    response = client.post(base + '/readings/history', headers=headers, json=window).json()
    assert response['total'] == 2 and response['readings'][0]['value'] == 0
    window['offset'] = 1
    gap = client.post(base + '/readings/history', headers=headers, json=window).json()['readings'][0]
    assert gap['value'] is None and gap['quality'] == 'missing' and gap['is_simulated']
    window['end'] = (NOW + timedelta(days=7, seconds=1)).isoformat()
    assert client.post(base + '/readings/history', headers=headers, json=window).status_code == 422


def test_seed_replay_pause_resume_override_missing_and_atomic_batches(runtime, monkeypatch):
    client, engine, prefix, headers, version, run, base = runtime
    with Session(engine) as db:
        first = tick_run(db, run['id'])
        db.commit()
    assert first['written'] == 7
    sensors = client.get(base + '/sensors', headers=headers).json()['sensors']
    assert {item['sensor_id']: item['generation_quality'] for item in sensors}['NoRange'] == 'config_missing'
    latest = client.post(base + '/readings/latest', headers=headers, json={'sensor_ids': ['Analog', 'Zero', 'Switch', 'NoRange']}).json()['readings']
    assert latest[1]['reading']['value'] == 0
    assert latest[2]['reading']['value'] in (0, 1)
    assert latest[3]['reading']['quality'] == 'config_missing' and latest[3]['reading']['value'] is None
    other = client.post(prefix + '/versions/' + version['id'] + '/simulation-runs', headers=headers, json={'seed': 42}).json()
    with Session(engine) as db:
        tick_run(db, other['id'])
        db.commit()
    other_base = prefix + '/versions/' + version['id'] + '/simulation-runs/' + other['id']
    replay = client.post(other_base + '/readings/latest', headers=headers, json={'sensor_ids': ['Analog']}).json()['readings'][0]
    assert latest[0]['reading']['value'] == replay['reading']['value']
    state = client.post(base + '/control', headers=headers, json={'expected_revision': 1, 'action': 'pause'}).json()
    assert state['status'] == 'paused'
    assert client.post(base + '/control', headers=headers, json={'expected_revision': 1, 'action': 'resume'}).status_code == 409
    with Session(engine) as db:
        assert tick_run(db, run['id'], utcnow() + timedelta(hours=1))['written'] == 0
        db.commit()
    for sensor_id, mode, value in [('Analog', 'value', 38.2), ('Zero', 'missing', None)]:
        response = client.put(base + '/overrides', headers=headers, json={'expected_revision': state['revision'],
                              'sensor_id': sensor_id, 'mode': mode, 'value': value})
        assert response.status_code == 200, response.text
        state = response.json()
    state = client.post(base + '/control', headers=headers, json={'expected_revision': state['revision'], 'action': 'resume'}).json()
    with Session(engine) as db:
        result = tick_run(db, run['id'])
        db.commit()
    assert result['written'] == 7
    result = client.post(base + '/readings/latest', headers=headers, json={'sensor_ids': ['Analog', 'Zero']}).json()['readings']
    assert result[0]['reading']['value'] == 38.2
    assert result[1]['reading']['value'] is None and result[1]['reading']['quality'] == 'missing'
    state = client.put(base + '/overrides', headers=headers, json={'expected_revision': state['revision'], 'sensor_id': 'Zero', 'mode': 'auto'}).json()
    assert 'Zero' not in state['overrides']
    import backend.simulation as module
    original = module.reading
    def broken(db, run, sensor_id, **kwargs):
        row = original(db, run, sensor_id, **kwargs)
        db.flush()
        if sensor_id == 'NoRange':
            raise RuntimeError('synthetic batch failure')
        return row
    monkeypatch.setattr(module, 'reading', broken)
    with pytest.raises(RuntimeError), Session(engine) as db:
        tick_run(db, other['id'], utcnow() + timedelta(seconds=20))
        db.commit()
    with Session(engine) as db:
        assert db.get(SimulationRun, other['id']).tick == 1
        assert db.scalar(select(func.count()).select_from(SimulationReading).where(SimulationReading.run_id == other['id'])) == 7


def test_runtime_scope_isolation_gates_and_request_validation(runtime):
    client, _, prefix, headers, version, run, base = runtime
    other_prefix, other_headers = workspace(client)
    assert client.get(base, headers=other_headers).status_code == 403
    foreign = base.replace(prefix, other_prefix)
    assert client.get(foreign, headers=other_headers).status_code == 404
    assert client.get(base).status_code == 401
    assert client.get(base.replace(version['id'], run['id']), headers=headers).status_code == 404
    assert client.get(base + '/sensors?version_id=foreign', headers=headers).status_code == 422
    assert client.post(base + '/readings/latest', headers=headers, json={'sensor_ids': ['unknown']}).status_code == 422
    assert client.post(base + '/readings/latest', headers=headers, json={'sensor_ids': ['Analog', 'Analog']}).status_code == 422
    assert client.post(base + '/readings/latest', headers=headers, json={'sensor_ids': ['Analog'], 'at': '2026-01-02T03:04:05'}).status_code == 422
    for record in [sample('Switch', 0.5), sample('Analog', None), sample('Analog', 0, quality='missing'),
                   sample('Analog', 'NaN'), sample('Analog', 'Infinity'), sample('Analog', True),
                   sample('Analog', '0.123456789'), sample('Analog', '1000000000000000001'),
                   sample('Analog', '/', quality='missing')]:
        inject(client, base, headers, [record], 422)
    inject(client, base, headers, [dict(sample('Analog', 1), is_simulated=False)], 422)
    for nonfinite in ('NaN', 'Infinity', '-Infinity'):
        response = client.post(base + '/readings', headers=dict(headers, **{'Content-Type': 'application/json'}),
                               content='{"readings":[{"sensor_id":"Analog","value":' + nonfinite + '}]}')
        assert response.status_code == 422
    inject(client, base, headers, [sample('Analog', 5), sample('unknown', 10)], 422)
    assert client.post(base + '/readings/latest', headers=headers, json={'sensor_ids': ['Analog']}).json()['readings'][0]['reading'] is None


def test_run_creation_requires_verified_graph_and_preserves_version_binding(environment, monkeypatch):
    client, _ = environment
    store = ConfigurationStore()
    monkeypatch.setitem(app.dependency_overrides, get_graph_store, lambda: store)
    prefix, headers = workspace(client)
    value = workflow_version(client, prefix, headers)
    path = prefix + '/versions/' + value['id'] + '/simulation-runs'
    assert client.post(path, headers=headers, json={}).status_code == 409
    instantiate(client, prefix, headers, value)
    store.failure = True
    assert client.post(path, headers=headers, json={}).status_code == 503
    assert client.get(path, headers=headers).json()['runs'] == []
    store.failure = False
    run = client.post(path, headers=headers, json={'boundary': 'inclusive'}).json()
    assert run['version_id'] == value['id'] and run['boundary'] == 'inclusive'
    second = workflow_version(client, prefix, headers)
    assert client.get(path.replace(value['id'], second['id']) + '/' + run['id'], headers=headers).status_code == 404


@pytest.mark.skipif(not REAL_SIMULATION, reason='requires isolated PostgreSQL row locks and constraints')
def test_real_simulation_locking_timezone_and_scope_constraints(runtime):
    assert os.getenv('SIMULATION_TEST_ISOLATED') == '1' and os.environ['POSTGRES_DB'].startswith(('sensor15check_', 'sensor16check_'))
    client, engine, prefix, headers, version, run, base = runtime
    assert engine.dialect.name == 'postgresql'
    now = utcnow()
    def tick():
        with Session(engine) as db:
            result = tick_run(db, run['id'], now)
            db.commit()
            return result
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: tick(), range(2)))
    assert sorted(item['written'] for item in results) == [0, 7]
    shifted = NOW.astimezone(timezone(timedelta(hours=8)))
    inject(client, base, headers, [sample('Analog', 0, shifted), sample('Analog', 1, NOW)])
    latest = client.post(base + '/readings/latest', headers=headers, json={'sensor_ids': ['Analog'], 'at': NOW.isoformat()}).json()['readings'][0]
    assert latest['reading']['value'] == 1 and latest['reading']['observed_at'] == NOW.isoformat()
    with pytest.raises(DBAPIError), engine.begin() as connection:
        connection.execute(text('INSERT INTO simulation_readings (workspace_id,version_id,run_id,sensor_id,value,observed_at,received_at,quality,is_simulated) '
                                "VALUES (:workspace,:version,:run,'Analog',0,now(),now(),'good',true)"),
                           {'workspace': 'foreign', 'version': version['id'], 'run': run['id']})
    for quality, value, simulated in [('good', None, True), ('missing', 0, True), ('good', 0, False)]:
        with pytest.raises(DBAPIError), engine.begin() as connection:
            connection.execute(text('INSERT INTO simulation_readings (workspace_id,version_id,run_id,sensor_id,value,observed_at,received_at,quality,is_simulated) '
                                    "VALUES (:workspace,:version,:run,'Analog',:value,now(),now(),:quality,:simulated)"),
                               {'workspace': prefix.rsplit('/', 1)[-1], 'version': version['id'], 'run': run['id'],
                                'value': value, 'quality': quality, 'simulated': simulated})
