"""Exercise the independent simulator and scoped runtime APIs in disposable real databases."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import time

import httpx
from openpyxl import Workbook


ROOT = Path(__file__).resolve().parents[1]


def synthetic_workbook():
    wb = Workbook()
    ws = wb.active
    ws.title = 'Synthetic'
    ws.append(['场站', '机组位号', '辅助系统', '子模块', '设备名称', '仪表/传感器ID',
               '信号类型', '单位', '量程（最小）', '量程（最大）', 'LL', 'L', 'H', 'HH', '开关量逻辑'])
    for row in [
        ['Analog', '模拟量', 'C', 0, 100, 10, 20, 80, 90, None],
        ['Zero', '模拟量', 'C', 0, 0, None, None, 0, None, None],
        ['Switch', '开关量', None, None, None, None, None, None, None, '0=关闭，1=开启'],
        ['NoRange', '模拟量', 'C', None, None, None, None, 35, None, None],
        ['NoThreshold', '模拟量', 'C', 0, 10, None, None, None, None, None],
        ['NoLogic', '开关量', None, None, None, None, None, None, None, None],
    ]:
        ws.append(['Station', 'Unit', 'System', None, 'Device', *row])
    data = BytesIO()
    wb.save(data)
    wb.close()
    return data.getvalue()


def main():
    suffix = secrets.token_hex(6)
    project = 'sensor15check' + suffix
    env = dict(os.environ, COMPOSE_FILE=str(ROOT / 'compose.yaml'), COMPOSE_PROJECT_NAME=project,
               COMPOSE_PROFILES='app', POSTGRES_DB='sensor15check_' + suffix, POSTGRES_USER='sensor',
               POSTGRES_PASSWORD=secrets.token_hex(18), NEO4J_PASSWORD=secrets.token_hex(18),
               POSTGRES_PORT='0', NEO4J_PORT='0', HTTP_PORT='0', SIMULATION_RUN_ID='')
    (ROOT / '.local').mkdir(exist_ok=True)

    def compose(*arguments, capture=False, check=True):
        result = subprocess.run(['docker', 'compose', '--profile', 'app', *arguments], cwd=ROOT, env=env,
                                text=True, stdout=subprocess.PIPE if capture else None, check=check)
        return result.stdout.strip() if capture else result.returncode

    def ready():
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            try:
                if httpx.get(base_url + '/health/ready', timeout=10).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(1)
        raise RuntimeError('isolated databases did not become ready')

    def stop(signum, frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    subprocess.run(['docker', 'info', '--format', 'Docker Engine {{.ServerVersion}}'], check=True)
    print('Isolated project: ' + project, flush=True)
    try:
        compose('config', '-q')
        compose('build', 'backend', 'frontend')
        compose('up', '-d')
        address = compose('port', 'frontend', '8080', capture=True)
        assert re.fullmatch(r'127\.0\.0\.1:\d+', address)
        base_url = 'http://' + address
        ready()
        compose('exec', '-T', 'backend', 'python', '-m', 'alembic', 'upgrade', 'head')
        compose('exec', '-T', 'backend', 'python', '-m', 'alembic', 'current')
        compose('exec', '-T', 'backend', 'python', '-m', 'alembic', 'check')
        compose('exec', '-T', '-e', 'RUN_DB_TESTS=1', '-e', 'RUN_WORKFLOW_DB_TESTS=1', '-e', 'WORKFLOW_TEST_ISOLATED=1',
                '-e', 'RUN_GRAPH_DB_TESTS=1', '-e', 'GRAPH_TEST_ISOLATED=1', '-e', 'RUN_SIMULATION_DB_TESTS=1',
                '-e', 'SIMULATION_TEST_ISOLATED=1', 'backend', 'python', '-m', 'pytest', '-q',
                '-o', 'cache_dir=/tmp/pytest-cache', 'backend')
        compose('exec', '-T', 'backend', 'python', '-m', 'pip', 'check')
        schema_check = """from sqlalchemy import inspect
from backend.db import get_engine
db=inspect(get_engine())
indexes={item['name'] for item in db.get_indexes('simulation_readings')}
assert {'ix_simulation_readings_scope_time','ix_simulation_readings_sensor_time'} <= indexes
timestamps={item['name']:item['type'].timezone for item in db.get_columns('simulation_readings') if item['name'] in ('observed_at','received_at')}
assert timestamps == {'observed_at':True,'received_at':True}
print('PASS: PostgreSQL timestamp types and runtime indexes')
"""
        compose('exec', '-T', 'backend', 'python', '-c', schema_check)
        with httpx.Client(base_url=base_url, timeout=90) as client:
            def call(method, path, status=200, **kwargs):
                response = client.request(method, path, **kwargs)
                assert response.status_code == status, f'{method} {path}: HTTP {response.status_code}'
                return response.json()

            def workspace(name):
                info = call('POST', '/api/workspaces', 201, json={'name': name})
                client.headers['Authorization'] = 'Bearer ' + info['access_token']
                return '/api/workspaces/' + info['id']

            def publish(prefix, filename, content, retain_all=False):
                batch = call('POST', prefix + '/imports', 201, files={'file': (filename, content)})
                value = call('POST', prefix + '/imports/' + batch['id'] + '/drafts', 201,
                             json={'expected_revision': batch['revision']})
                choices = []
                for conflict in value['conflicts']:
                    assert retain_all and conflict['field'] in {'instrument', 'instrument_function', 'device_function'}
                    choices.append({'conflict_id': conflict['id'], 'strategy': 'retain_all',
                                    'reason': 'Isolated test: preserve all descriptive candidates without business preference'})
                if choices:
                    value = call('PUT', prefix + '/drafts/' + value['id'] + '/resolutions',
                                 json={'expected_revision': value['revision'], 'resolutions': choices})
                value = call('POST', prefix + '/drafts/' + value['id'] + '/review', json={
                    'expected_revision': value['revision'], 'decision': 'approve', 'reviewer': 'Local isolated validation',
                    'note': 'Simulation test only; no production approval or business preference'})
                return call('POST', prefix + '/drafts/' + value['id'] + '/publish', 201,
                            json={'expected_revision': value['revision']})

            def instantiate(prefix, value):
                return call('POST', prefix + '/versions/' + value['id'] + '/instantiate', json={'expected_digest': value['digest']})

            prefix = workspace('Synthetic runtime acceptance')
            value = publish(prefix, 'simulation.xlsx', synthetic_workbook())
            run_path = prefix + '/versions/' + value['id'] + '/simulation-runs'
            call('POST', run_path, 409, json={})
            instantiate(prefix, value)
            state = call('POST', run_path, 201, json={'seed': 123})
            assert state['interval_seconds'] == 5 and state['sensor_count'] == 6
            base = run_path + '/' + state['id']
            env['SIMULATION_RUN_ID'] = state['id']
            no_reading = call('POST', base + '/readings/compare', json={'sensor_ids': ['Analog']})['readings'][0]
            assert no_reading['comparison']['status'] == 'no_reading'
            compose('--profile', 'simulation', 'up', '-d', '--no-deps', '--build', 'simulator')

            def wait_tick(expected, timeout=20):
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    current = call('GET', base)
                    if current['tick'] >= expected:
                        return current
                    time.sleep(0.2)
                raise RuntimeError('independent simulator did not commit the expected batch')

            state = wait_tick(2)
            state = call('POST', base + '/control', json={'expected_revision': state['revision'], 'action': 'pause'})
            paused_tick = state['tick']
            time.sleep(5.5)
            assert call('GET', base)['tick'] == paused_tick
            history_body = {'sensor_id': 'Analog', 'start': state['created_at'], 'end': datetime.now(timezone.utc).isoformat()}
            history = call('POST', base + '/readings/history', json=history_body)['readings']
            assert len(history) >= 2
            gap = (datetime.fromisoformat(history[1]['observed_at']) - datetime.fromisoformat(history[0]['observed_at'])).total_seconds()
            assert 5 <= gap < 10
            first_seed_value = history[0]['value']
            for sensor_id, mode, number in [('Analog', 'value', 38.2), ('Zero', 'missing', None), ('Switch', 'value', 1)]:
                state = call('PUT', base + '/overrides', json={'expected_revision': state['revision'],
                             'sensor_id': sensor_id, 'mode': mode, 'value': number})
            call('POST', base + '/control', 409, json={'expected_revision': 1, 'action': 'resume'})
            state = call('POST', base + '/control', json={'expected_revision': state['revision'], 'action': 'resume'})
            state = wait_tick(paused_tick + 1)
            state = call('POST', base + '/control', json={'expected_revision': state['revision'], 'action': 'pause'})
            result = call('POST', base + '/readings/compare', json={'sensor_ids': ['Analog', 'Zero', 'Switch', 'NoRange', 'NoThreshold']})['readings']
            assert result[0]['reading']['value'] == 38.2
            assert result[1]['reading']['value'] is None and result[1]['reading']['quality'] == 'missing'
            assert result[2]['comparison']['status'] == 'switch_state' and result[2]['comparison']['state_label'] == '开启'
            assert result[2]['comparison']['thresholds'] is None
            assert result[3]['reading']['quality'] == 'config_missing'
            assert result[4]['comparison']['status'] == 'thresholds_missing'
            replay = call('POST', run_path, 201, json={'seed': 123})
            compose('--profile', 'simulation', 'run', '--rm', '--no-deps', 'simulator', 'python', '-m', 'backend.simulator',
                    '--run-id', replay['id'], '--once')
            replay_base = run_path + '/' + replay['id']
            assert call('POST', replay_base + '/readings/latest', json={'sensor_ids': ['Analog']})['readings'][0]['reading']['value'] == first_seed_value

            anchor = datetime.now(timezone.utc)
            def inject(sensor_id, number, quality='good', observed_at=anchor):
                return call('POST', base + '/readings', 201, json={'readings': [{'sensor_id': sensor_id, 'value': number,
                            'quality': quality, 'observed_at': observed_at.isoformat()}]})
            for number, level in [(5, 'LL'), (15, 'L'), (85, 'H'), (95, 'HH')]:
                inject('Analog', number)
                assert call('POST', base + '/readings/compare', json={'sensor_ids': ['Analog'], 'at': anchor.isoformat()})['readings'][0]['comparison']['level'] == level
            inject('Analog', 50)
            last = inject('Analog', 95, 'bad')['readings'][0]
            inject('Analog', 999, observed_at=anchor + timedelta(hours=1))
            inject('Zero', 0)
            for nonfinite in ('NaN', 'Infinity', '-Infinity'):
                response = client.post(base + '/readings', headers={'Content-Type': 'application/json'},
                                       content='{"readings":[{"sensor_id":"Analog","value":' + nonfinite + '}]}')
                assert response.status_code == 422
            tied = call('POST', base + '/readings/compare', json={'sensor_ids': ['Analog', 'Zero'], 'at': anchor.isoformat()})['readings']
            assert tied[0]['reading']['id'] == last['id'] and tied[0]['comparison']['status'] == 'reading_bad'
            assert tied[1]['reading']['value'] == 0 and tied[1]['comparison']['thresholds']['H'] == 0
            stale = call('POST', base + '/readings/compare', json={'sensor_ids': ['Zero'], 'at': (anchor + timedelta(seconds=16)).isoformat()})
            assert stale['readings'][0]['comparison']['status'] == 'stale'
            history_body['sensor_id'], history_body['end'] = 'Zero', datetime.now(timezone.utc).isoformat()
            assert any(item['quality'] == 'missing' and item['value'] is None for item in call('POST', base + '/readings/history', json=history_body)['readings'])
            saved = call('POST', base + '/readings/latest', json={'sensor_ids': ['Analog', 'Zero'], 'at': anchor.isoformat()})
            compose('up', '-d', '--no-deps', '--force-recreate', 'backend')
            ready()
            assert call('POST', base + '/readings/latest', json={'sensor_ids': ['Analog', 'Zero'], 'at': anchor.isoformat()}) == saved
            compose('--profile', 'simulation', 'up', '-d', '--no-deps', '--force-recreate', 'simulator')
            once = compose('--profile', 'simulation', 'exec', '-T', 'simulator', 'python', '-m', 'backend.simulator',
                           '--run-id', state['id'], '--once', capture=True)
            assert json.loads(once)['written'] == 0
            assert call('GET', base)['tick'] == state['tick'] and call('GET', base)['overrides'] == state['overrides']
            print('PASS: independent 5-second worker, pause/resume, overrides, missing gaps, seeded replay, temporal queries and container persistence', flush=True)

            original = Path(os.getenv('SENSOR_WORKBOOK', str(ROOT.parent / '泰安schema_v3-最终版 20260626_2.xlsx'))).resolve()
            before = sha256(original.read_bytes()).hexdigest()
            real_prefix = workspace('Local real-data simulation validation; all descriptions retained')
            real_version = publish(real_prefix, original.name, original.read_bytes(), retain_all=True)
            graph = instantiate(real_prefix, real_version)['counts']
            real_run_path = real_prefix + '/versions/' + real_version['id'] + '/simulation-runs'
            real_run = call('POST', real_run_path, 201, json={'seed': 2026})
            assert real_run['sensor_count'] == 190
            compose('--profile', 'simulation', 'run', '--rm', '--no-deps', 'simulator', 'python', '-m', 'backend.simulator',
                    '--run-id', real_run['id'], '--once')
            real_base = real_run_path + '/' + real_run['id']
            sensors = call('GET', real_base + '/sensors?limit=100')['sensors'] + call('GET', real_base + '/sensors?offset=100&limit=100')['sensors']
            assert len(sensors) == 190 and len({item['sensor_id'] for item in sensors}) == 190
            quality_counts = {}
            missing_details = {}
            for offset in range(0, len(sensors), 100):
                values = call('POST', real_base + '/readings/latest', json={'sensor_ids': [item['sensor_id'] for item in sensors[offset:offset + 100]]})['readings']
                for item in values:
                    row = item['reading']
                    assert row is not None and row['is_simulated']
                    assert (row['quality'] == 'good') == (row['value'] is not None)
                    quality_counts[row['quality']] = quality_counts.get(row['quality'], 0) + 1
                    if row['quality'] != 'good':
                        missing_details[row['detail']] = missing_details.get(row['detail'], 0) + 1
            assert sum(quality_counts.values()) == 190 and sha256(original.read_bytes()).hexdigest() == before
            report = {'source_digest': before, 'sensor_count': 190, 'quality_counts': quality_counts,
                      'configuration_issue_counts': missing_details,
                      'graph_counts': graph, 'prior_device_target_met': graph['device_count'] == 71,
                      'default_interval_seconds': 5, 'observed_interval_seconds': gap,
                      'pause_resume': True, 'seeded_replay': True, 'container_persistence': True,
                      'all_readings_simulated': True, 'review_policy': 'isolated test only; all descriptive candidates retained'}
            (ROOT / '.local/sensor-1.5-result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
            print('PASS: real-data configurations produced 190 explicitly simulated readings; qualities=' + json.dumps(quality_counts), flush=True)
            print('NOTE: previous Device total remains 73 / associated 71; prior 1.2 and 1.4 count criteria remain unchanged', flush=True)
        print('PASS: 1.5 simulation acceptance', flush=True)
        return 0
    finally:
        if compose('--profile', 'simulation', 'down', '-v', '--remove-orphans', '--rmi', 'local', check=False):
            raise RuntimeError('cleanup failed for ' + project)


if __name__ == '__main__':
    raise SystemExit(main())
