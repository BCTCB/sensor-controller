"""Run 1.3 acceptance in an isolated Compose project, then remove its resources."""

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
    buffer = BytesIO()
    wb.save(buffer)
    wb.close()
    return buffer.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser', action='store_true', help='pause before cleanup for a browser check')
    args = parser.parse_args()
    if args.browser and not sys.stdin.isatty():
        parser.error('--browser requires an interactive terminal')
    suffix = secrets.token_hex(6)
    project = 'sensor13check' + suffix
    env = dict(os.environ, COMPOSE_FILE=str(ROOT / 'compose.yaml'), COMPOSE_PROJECT_NAME=project,
               COMPOSE_PROFILES='app', POSTGRES_DB='sensor13check_' + suffix, POSTGRES_USER='sensor',
               POSTGRES_PASSWORD=secrets.token_hex(18), NEO4J_PASSWORD=secrets.token_hex(18),
               POSTGRES_PORT='0', NEO4J_PORT='0', HTTP_PORT='0')

    def compose(*arguments, capture=False, check=True):
        value = subprocess.run(['docker', 'compose', '--profile', 'app', *arguments], cwd=ROOT, env=env,
                               text=True, stdout=subprocess.PIPE if capture else None, check=check)
        return value.stdout.strip() if capture else value.returncode

    def wait_ready():
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            try:
                result = httpx.get(base_url + '/health/ready', timeout=10)
                if result.status_code == 200 and result.json() == {
                    'status': 'ready', 'dependencies': {'postgresql': True, 'neo4j': True},
                }:
                    assert httpx.get(base_url + '/health/live').json() == {'status': 'alive'}
                    return
            except httpx.HTTPError:
                pass
            time.sleep(1)
        raise RuntimeError('test services did not become ready')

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
        wait_ready()
        compose('exec', '-T', 'backend', 'python', '-m', 'alembic', 'upgrade', 'head')
        compose('exec', '-T', 'backend', 'python', '-m', 'alembic', 'current')
        compose('exec', '-T', 'backend', 'python', '-m', 'alembic', 'check')
        compose('exec', '-T', '-e', 'RUN_DB_TESTS=1', '-e', 'RUN_WORKFLOW_DB_TESTS=1',
                '-e', 'WORKFLOW_TEST_ISOLATED=1', 'backend', 'python', '-m', 'pytest', '-q',
                '-o', 'cache_dir=/tmp/pytest-cache', 'backend')
        fixture = synthetic_workbook()
        (ROOT / '.local').mkdir(exist_ok=True)
        (ROOT / '.local/sensor-1.3-browser.xlsx').write_bytes(fixture)
        with httpx.Client(base_url=base_url, timeout=60) as client:
            def call(method, path, status=200, **kwargs):
                response = client.request(method, path, **kwargs)
                assert response.status_code == status, f'{method} {path}: HTTP {response.status_code}'
                return response.json()

            info = call('POST', '/api/workspaces', 201, json={'name': 'Synthetic HTTP acceptance'})
            client.headers['Authorization'] = 'Bearer ' + info['access_token']
            prefix = '/api/workspaces/' + info['id']
            batch = call('POST', prefix + '/imports', 201, files={'file': ('synthetic.xlsx', fixture)})
            value = call('POST', prefix + '/imports/' + batch['id'] + '/drafts', 201, json={'expected_revision': batch['revision']})

            def approve(value):
                choices = [{'conflict_id': conflict['id'], 'variant_index': 0, 'reason': 'Synthetic fixture choice'}
                           for conflict in value['conflicts']]
                if choices:
                    value = call('PUT', prefix + '/drafts/' + value['id'] + '/resolutions', json={
                        'expected_revision': value['revision'], 'resolutions': choices})
                return call('POST', prefix + '/drafts/' + value['id'] + '/review', json={
                    'expected_revision': value['revision'], 'decision': 'approve', 'reviewer': 'Synthetic reviewer'})

            call('POST', prefix + '/drafts/' + value['id'] + '/publish', 409, json={'expected_revision': value['revision']})
            value = approve(value)
            first = call('POST', prefix + '/drafts/' + value['id'] + '/publish', 201, json={'expected_revision': value['revision']})
            old = call('GET', prefix + '/versions/' + first['id'])
            call('PUT', prefix + '/imports/' + batch['id'] + '/mapping', json={
                'expected_revision': batch['revision'], 'sheet_mappings': {'Synthetic': {'columns': {'8': 'range_max'}}}})
            value = call('GET', prefix + '/drafts/' + value['id'])
            assert value['stale'] and value['approval'] is None
            call('POST', prefix + '/drafts/' + value['id'] + '/publish', 409, json={'expected_revision': value['revision']})
            value = call('POST', prefix + '/drafts/' + value['id'] + '/recompute', json={'expected_revision': value['revision']})
            value = approve(value)
            second = call('POST', prefix + '/drafts/' + value['id'] + '/publish', 201, json={'expected_revision': value['revision']})
            assert (first['number'], second['number']) == (1, 2)
            assert call('GET', prefix + '/versions/' + first['id']) == old
            sources = call('GET', prefix + '/versions/' + first['id'] + '/sources')
            assert sources['total'] == 4 and sources['records'][0]['cells']['H2']['value'] == 0
            compose('up', '-d', '--no-deps', '--force-recreate', 'backend')
            wait_ready()
            assert call('GET', prefix + '/versions/' + first['id']) == old
            assert len(call('GET', prefix + '/versions')['versions']) == 2
            print('PASS: real HTTP upload, mapping, review, two versions, provenance and persistence after API replacement', flush=True)

            original = Path(os.getenv('SENSOR_WORKBOOK', str(ROOT.parent / '泰安schema_v3-最终版 20260626_2.xlsx'))).resolve()
            before = sha256(original.read_bytes()).hexdigest()
            info = call('POST', '/api/workspaces', 201, json={'name': 'Local workbook inspection'})
            client.headers['Authorization'] = 'Bearer ' + info['access_token']
            prefix = '/api/workspaces/' + info['id']
            batch = call('POST', prefix + '/imports', 201, files={'file': (original.name, original.read_bytes())})
            assert {key: batch['summary'][key] for key in ('row_count', 'path_count', 'associated_path_count', 'id_count', 'pair_count')} == {
                'row_count': 210, 'path_count': 73, 'associated_path_count': 71, 'id_count': 190, 'pair_count': 208}
            value = call('POST', prefix + '/imports/' + batch['id'] + '/drafts', 201, json={'expected_revision': batch['revision']})
            assert len(value['conflicts']) == 20
            assert sum(node['type'] == 'Device' for node in value['ontology']['instances']) == 73
            call('POST', prefix + '/drafts/' + value['id'] + '/review', 409, json={
                'expected_revision': value['revision'], 'decision': 'approve', 'reviewer': 'Inspection only'})
            assert sha256(original.read_bytes()).hexdigest() == before
            print('PASS: real workbook retains 210 rows / 73 paths (71 associated) / 190 IDs / 208 pairs; 20 conflicts block approval; source unchanged', flush=True)
        if args.browser:
            print('BROWSER_URL=' + base_url, flush=True)
            input('Check the synthetic browser workflow, then press Enter to clean up: ')
        print('PASS: 1.3 workflow acceptance', flush=True)
    finally:
        if compose('down', '-v', '--remove-orphans', '--rmi', 'local', check=False):
            raise RuntimeError('cleanup failed for ' + project)


if __name__ == '__main__':
    main()
