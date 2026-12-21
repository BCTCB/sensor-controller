"""Verify isolated graph materialization; preserve and report the original count discrepancy."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import time

import httpx
from openpyxl import Workbook


ROOT = Path(__file__).resolve().parents[1]


def synthetic_workbook():
    wb = Workbook()
    ws = wb.active
    ws.title = 'Synthetic'
    ws.append(['场站', '机组位号', '辅助系统', '子模块', '设备名称', '仪表/传感器ID', '单位', 'H'])
    for row in [
        ['Station', 'Unit', 'System', None, 'Device', 'Sensor_A', 'C', 0],
        ['Station', 'Unit', 'System', None, 'Device', 'Sensor_A', 'C', 10],
        ['Station', 'Unit', 'OtherSystem', 'Section', 'Device', 'Sensor_A', 'C', 0],
        ['Station', 'Unit', 'System', None, 'NoSensorDevice', None, None, None],
    ]:
        ws.append(row)
    value = BytesIO()
    wb.save(value)
    wb.close()
    return value.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser', action='store_true', help='pause before cleanup for a synthetic browser check')
    args = parser.parse_args()
    if args.browser and not sys.stdin.isatty():
        parser.error('--browser requires an interactive terminal')
    suffix = secrets.token_hex(6)
    project = 'sensor14check' + suffix
    env = dict(os.environ, COMPOSE_FILE=str(ROOT / 'compose.yaml'), COMPOSE_PROJECT_NAME=project,
               COMPOSE_PROFILES='app', POSTGRES_DB='sensor14check_' + suffix, POSTGRES_USER='sensor',
               POSTGRES_PASSWORD=secrets.token_hex(18), NEO4J_PASSWORD=secrets.token_hex(18),
               POSTGRES_PORT='0', NEO4J_PORT='0', HTTP_PORT='0')

    def compose(*arguments, capture=False, check=True):
        result = subprocess.run(['docker', 'compose', '--profile', 'app', *arguments], cwd=ROOT, env=env,
                                text=True, stdout=subprocess.PIPE if capture else None, check=check)
        return result.stdout.strip() if capture else result.returncode

    def ready():
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            try:
                response = httpx.get(base_url + '/health/ready', timeout=10)
                if response.status_code == 200:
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
                '-e', 'RUN_GRAPH_DB_TESTS=1', '-e', 'GRAPH_TEST_ISOLATED=1', 'backend', 'python', '-m', 'pytest',
                '-q', '-o', 'cache_dir=/tmp/pytest-cache', 'backend')
        fixture = synthetic_workbook()
        (ROOT / '.local/sensor-1.4-browser.xlsx').write_bytes(fixture)
        with httpx.Client(base_url=base_url, timeout=90) as client:
            def call(method, path, status=200, **kwargs):
                response = client.request(method, path, **kwargs)
                assert response.status_code == status, f'{method} {path}: HTTP {response.status_code}'
                return response.json()

            def workspace(name):
                info = call('POST', '/api/workspaces', 201, json={'name': name})
                client.headers['Authorization'] = 'Bearer ' + info['access_token']
                return '/api/workspaces/' + info['id']

            def publish_data(prefix, filename, content, mapping=None, keep_all=False):
                batch = call('POST', prefix + '/imports', 201, files={'file': (filename, content)})
                if mapping:
                    batch = call('PUT', prefix + '/imports/' + batch['id'] + '/mapping', json={
                        'expected_revision': batch['revision'], 'sheet_mappings': mapping})
                value = call('POST', prefix + '/imports/' + batch['id'] + '/drafts', 201, json={'expected_revision': batch['revision']})
                choices = []
                for conflict in value['conflicts']:
                    if keep_all:
                        assert conflict['field'] in {'instrument', 'instrument_function', 'device_function'}
                        assert all(isinstance(item['value'], str) for item in conflict['variants'])
                    choices.append({'conflict_id': conflict['id'], 'strategy': 'retain_all' if keep_all else 'select',
                                    'variant_index': None if keep_all else 0,
                                    'reason': 'Isolated test: retain every descriptive alternative' if keep_all else 'Synthetic fixture: select zero'})
                if choices:
                    value = call('PUT', prefix + '/drafts/' + value['id'] + '/resolutions', json={
                        'expected_revision': value['revision'], 'resolutions': choices})
                value = call('POST', prefix + '/drafts/' + value['id'] + '/review', json={
                    'expected_revision': value['revision'], 'decision': 'approve',
                    'reviewer': 'Local isolated validation', 'note': 'Test-only policy; no preferred business description is selected'})
                return call('POST', prefix + '/drafts/' + value['id'] + '/publish', 201, json={'expected_revision': value['revision']})

            def instantiate(prefix, value, status=200):
                return call('POST', prefix + '/versions/' + value['id'] + '/instantiate', status,
                            json={'expected_digest': value['digest']})

            prefix = workspace('Synthetic graph acceptance')
            first = publish_data(prefix, 'synthetic.xlsx', fixture)
            first_counts = instantiate(prefix, first)['counts']
            assert instantiate(prefix, first)['counts'] == first_counts
            assert first_counts['device_count'] == 3 and first_counts['has_sensor_count'] == 2
            call('PUT', prefix + '/query-target', json={'version_id': first['id'], 'expected_revision': 0})
            old_query = call('GET', prefix + '/graph/devices?device=Device')
            assert old_query['total'] == 2
            second = publish_data(prefix, 'synthetic.xlsx', fixture, {'Synthetic': {'columns': {'8': 'range_max'}}})
            compose('stop', 'neo4j')
            instantiate(prefix, second, 503)
            failed = call('GET', prefix + '/versions/' + second['id'] + '/materialization')
            assert failed['status'] == 'failed' and not failed['queryable']
            call('PUT', prefix + '/query-target', 409, json={'version_id': second['id'], 'expected_revision': 1})
            assert call('GET', prefix + '/query-target')['version_id'] == first['id']
            compose('start', 'neo4j')
            ready()
            assert call('GET', prefix + '/graph/devices?device=Device') == old_query
            assert instantiate(prefix, second)['counts'] == first_counts
            assert instantiate(prefix, second)['counts'] == first_counts
            call('PUT', prefix + '/query-target', json={'version_id': second['id'], 'expected_revision': 1})
            current = call('GET', prefix + '/graph/devices?device=Device')
            assert current['devices'][0]['sensors'][0]['properties']['range_max'] == 0
            assert call('GET', prefix + '/versions/' + first['id'] + '/graph/devices?device=Device') == old_query
            assert call('GET', prefix + '/versions/' + first['id'] + '/graph/sources?sensor_id=Sensor_A')['total'] == 3
            compose('up', '-d', '--no-deps', '--force-recreate', 'backend')
            ready()
            assert call('GET', prefix + '/query-target')['version_id'] == second['id']
            assert call('GET', prefix + '/graph/devices?device=Device') == current
            print('PASS: HTTP idempotence, real Neo4j outage/retry, target gate, old version/source reads and API replacement persistence', flush=True)

            original = Path(os.getenv('SENSOR_WORKBOOK', str(ROOT.parent / '泰安schema_v3-最终版 20260626_2.xlsx'))).resolve()
            before = sha256(original.read_bytes()).hexdigest()
            prefix = workspace('Local real-data validation; all descriptions retained')
            value = publish_data(prefix, original.name, original.read_bytes(), keep_all=True)
            first_counts = instantiate(prefix, value)['counts']
            second_counts = instantiate(prefix, value)['counts']
            assert first_counts == second_counts
            assert {key: second_counts[key] for key in ('device_count', 'associated_device_count', 'sensor_count', 'has_sensor_count')} == {
                'device_count': 73, 'associated_device_count': 71, 'sensor_count': 190, 'has_sensor_count': 208}
            devices = call('GET', prefix + '/versions/' + value['id'] + '/graph/devices?limit=100')
            unlinked = [item for item in devices['devices'] if not item['sensors']]
            assert len(unlinked) == 2
            for item in unlinked:
                assert call('GET', prefix + '/versions/' + value['id'] + '/graph/sources', params={'device_id': item['device_id']})['total'] > 0
            assert sha256(original.read_bytes()).hexdigest() == before
            report = {'source_digest': before, 'counts': second_counts, 'repeat_counts_unchanged': True,
                      'legacy_device_target': 71, 'legacy_device_target_met': second_counts['device_count'] == 71,
                      'unlinked_devices_preserved': unlinked,
                      'review_policy': 'isolated test only; retain all existing descriptive candidates, no business preference'}
            (ROOT / '.local/sensor-1.4-counts.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
            print('PASS: real-data repeat writes retain 73 full devices / 71 associated devices / 190 sensors / 208 HAS_SENSOR; all descriptions and source rows retained', flush=True)
        if args.browser:
            print('BROWSER_URL=' + base_url, flush=True)
            input('Check the synthetic graph UI, then press Enter to clean up: ')
        print('PASS: graph functionality and integration checks', flush=True)
        if not report['legacy_device_target_met']:
            print('COUNT DIFFERENCE: original 71 total Device nodes versus actual 73 (71 associated + 2 without IDs); no nodes removed', flush=True)
            return 1
        return 0
    finally:
        if compose('down', '-v', '--remove-orphans', '--rmi', 'local', check=False):
            raise RuntimeError('cleanup failed for ' + project)


if __name__ == '__main__':
    raise SystemExit(main())
