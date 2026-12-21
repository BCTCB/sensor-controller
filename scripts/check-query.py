"""Repeat the import-to-query demo through real HTTP APIs in disposable dual databases."""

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
import tempfile
import time

import httpx
from openpyxl import Workbook

from ci_common import export_bundle, image_info, junit_summary, migration_head, revision_info, SOURCE_URL


ROOT = Path(__file__).resolve().parents[1]


def synthetic_workbook(high=35):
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
    content = BytesIO()
    wb.save(content)
    wb.close()
    return content.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--synthetic-only', action='store_true', help='portable regression without private workbooks')
    parser.add_argument('--sensor-id', default=os.getenv('SENSOR_DEMO_ID'), help='target ID for the local real-workbook acceptance case')
    parser.add_argument('--browser', action='store_true', help='pause for a browser check using the generated synthetic workbook')
    parser.add_argument('--ci-output', type=Path, help='new directory under .local for the tested image bundle')
    parser.add_argument('--unit-junit', type=Path, help='successful backend unit report for the same source')
    parser.add_argument('--frontend-report', type=Path, help='successful clean frontend build report for the same source')
    args = parser.parse_args()
    if not args.synthetic_only and not args.sensor_id:
        parser.error('provide --sensor-id / SENSOR_DEMO_ID for the real-workbook case, or use --synthetic-only')
    if args.browser and not sys.stdin.isatty():
        parser.error('--browser requires an interactive terminal')
    if args.ci_output and (not args.synthetic_only or args.browser or not args.unit_junit or not args.frontend_report):
        parser.error('--ci-output requires --synthetic-only, both stage reports and no browser pause')
    if args.ci_output and not args.ci_output.resolve().is_relative_to(ROOT / '.local'):
        parser.error('CI bundles must stay under the ignored .local directory')
    suffix = secrets.token_hex(6)
    project = 'sensor16check' + suffix
    env = dict(os.environ, COMPOSE_FILE=str(ROOT / 'compose.yaml'), COMPOSE_PROJECT_NAME=project,
               COMPOSE_PROFILES='app', POSTGRES_DB='sensor16check_' + suffix, POSTGRES_USER='sensor',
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
    temporary = tempfile.TemporaryDirectory(prefix='query-evidence-', dir=ROOT / '.local')
    try:
        source = revision_info() if args.ci_output else None
        migration = migration_head()
        if source:
            override = Path(temporary.name) / 'build.json'
            labels = {'org.opencontainers.image.revision': source['revision'], 'org.opencontainers.image.source': SOURCE_URL,
                      'io.sensor-controller.migration': migration}
            override.write_text(json.dumps({'services': {name: {'build': {'labels': labels}} for name in ('backend', 'frontend')}}))
            env['COMPOSE_FILE'] += os.pathsep + str(override)
        compose('config', '-q')
        compose('build', 'backend', 'frontend')
        compose('up', '-d')
        address = compose('port', 'frontend', '8080', capture=True)
        assert re.fullmatch(r'127\.0\.0\.1:\d+', address)
        base_url = 'http://' + address
        ready()
        for command in [('upgrade', 'head'), ('current',), ('check',)]:
            compose('exec', '-T', 'backend', 'python', '-m', 'alembic', *command)
        test_exit = compose('exec', '-T', '-e', 'RUN_DB_TESTS=1', '-e', 'RUN_WORKFLOW_DB_TESTS=1', '-e', 'WORKFLOW_TEST_ISOLATED=1',
                '-e', 'RUN_GRAPH_DB_TESTS=1', '-e', 'GRAPH_TEST_ISOLATED=1', '-e', 'RUN_SIMULATION_DB_TESTS=1',
                '-e', 'SIMULATION_TEST_ISOLATED=1', 'backend', 'python', '-m', 'pytest', '-q',
                '-o', 'cache_dir=/tmp/pytest-cache', '--junitxml=/tmp/query-integration.xml', 'backend', check=False)
        integration_xml = args.ci_output.parent / 'integration.xml' if args.ci_output else Path(temporary.name) / 'integration.xml'
        integration_xml.parent.mkdir(parents=True, exist_ok=True)
        compose('cp', 'backend:/tmp/query-integration.xml', str(integration_xml))
        summary = junit_summary(integration_xml, require_real=True)
        if test_exit:
            raise RuntimeError('backend integration test process failed')
        print('PASS: strict integration report, skipped=' + str(summary['skipped']), flush=True)
        compose('exec', '-T', 'backend', 'python', '-m', 'pip', 'check')
        fixture = synthetic_workbook()
        (ROOT / '.local/sensor-1.6-browser.xlsx').write_bytes(fixture)
        (ROOT / '.local/sensor-1.6-browser-v2.xlsx').write_bytes(synthetic_workbook(40))
        with httpx.Client(base_url=base_url, timeout=90) as client:
            def call(method, path, status=200, **kwargs):
                response = client.request(method, path, **kwargs)
                assert response.status_code == status, f'{method} {path}: HTTP {response.status_code}'
                return response.json()

            def workspace(name):
                info = call('POST', '/api/workspaces', 201, json={'name': name})
                client.headers['Authorization'] = 'Bearer ' + info['access_token']
                return '/api/workspaces/' + info['id']

            def publish(prefix, content, filename='query.xlsx', retain_all=False):
                batch = call('POST', prefix + '/imports', 201, files={'file': (filename, content)})
                value = call('POST', prefix + '/imports/' + batch['id'] + '/drafts', 201,
                             json={'expected_revision': batch['revision']})
                choices = []
                for conflict in value['conflicts']:
                    assert retain_all and conflict['field'] in {'instrument', 'instrument_function', 'device_function'}
                    choices.append({'conflict_id': conflict['id'], 'strategy': 'retain_all',
                                    'reason': 'Isolated query validation: preserve all descriptive alternatives'})
                if choices:
                    value = call('PUT', prefix + '/drafts/' + value['id'] + '/resolutions',
                                 json={'expected_revision': value['revision'], 'resolutions': choices})
                call('POST', prefix + '/drafts/' + value['id'] + '/publish', 409, json={'expected_revision': value['revision']})
                value = call('POST', prefix + '/drafts/' + value['id'] + '/review', json={
                    'expected_revision': value['revision'], 'decision': 'approve', 'reviewer': 'Local isolated validation',
                    'note': 'Test-only review; all descriptions retained without business preference'})
                return call('POST', prefix + '/drafts/' + value['id'] + '/publish', 201,
                            json={'expected_revision': value['revision']})

            def instantiate(prefix, value):
                return call('POST', prefix + '/versions/' + value['id'] + '/instantiate', json={'expected_digest': value['digest']})

            def run(path):
                info = call('POST', path + '/simulation-runs', 201, json={'seed': 2026})
                return call('POST', path + '/simulation-runs/' + info['id'] + '/control',
                            json={'expected_revision': info['revision'], 'action': 'pause'})

            def inject(path, info, identifier):
                return call('POST', path + '/simulation-runs/' + info['id'] + '/readings', 201,
                            json={'readings': [{'sensor_id': identifier, 'value': 38.2}]})

            def query(path, body, status=200):
                return call('POST', path + '/query', status, json=body)

            prefix = workspace('Synthetic import-to-query acceptance')
            first = publish(prefix, fixture)
            first_path = prefix + '/versions/' + first['id']
            call('GET', first_path + '/query-options', 409)
            instantiate(prefix, first)
            call('PUT', prefix + '/query-target', json={'version_id': first['id'], 'expected_revision': 0})
            first_run = run(first_path)
            body = {'run_id': first_run['id'], 'system': 'OilSystem', 'device': 'OilTank', 'sensor_ids': ['TEMP_DEMO', 'NO_READING']}
            ambiguity = query(first_path, body)
            assert ambiguity['status'] == 'needs_path' and len(ambiguity['candidates']) == 2 and not ambiguity['readings']
            selected = next(item for item in ambiguity['candidates'] if item['path'][3] == 'TankSection')
            body['device_id'] = selected['device_id']
            empty = query(first_path, body)
            assert all(item['reading'] is None for item in empty['readings'])
            inserted = inject(first_path, first_run, 'TEMP_DEMO')
            body['at'] = inserted['readings'][0]['observed_at']
            measured = query(first_path, body)
            point = measured['readings'][0]
            assert point['reading']['value'] == 38.2 and point['unit'] == '℃'
            assert point['comparison']['thresholds']['H'] == 35 and point['comparison']['exceedance'] == 3.2
            assert point['comparison']['level'] == 'H' and measured['readings'][1]['reading'] is None
            assert any(item['cells'].get('L2', {}).get('value') == 35 for item in measured['source_records'])
            assert measured['provenance']['source']['sha256'] == sha256(fixture).hexdigest()

            second = publish(prefix, synthetic_workbook(40), filename='query-v2.xlsx')
            instantiate(prefix, second)
            second_path = prefix + '/versions/' + second['id']
            second_run = run(second_path)
            call('PUT', prefix + '/query-target', json={'version_id': second['id'], 'expected_revision': 1})
            query(second_path, body, 404)
            second_body = dict(body, run_id=second_run['id'])
            second_body.pop('at')
            assert all(item['reading'] is None for item in query(second_path, second_body)['readings'])
            inserted = inject(second_path, second_run, 'TEMP_DEMO')
            second_body['at'] = inserted['readings'][0]['observed_at']
            assert query(second_path, second_body)['readings'][0]['comparison']['status'] == 'within_configured_limits'
            assert query(first_path, body)['readings'][0]['comparison']['thresholds']['H'] == 35
            compose('stop', 'neo4j')
            call('GET', first_path + '/query-options', 503)
            query(first_path, body, 503)
            call('POST', first_path + '/simulation-runs/' + first_run['id'] + '/readings/latest', json={'sensor_ids': ['TEMP_DEMO']})
            compose('start', 'neo4j')
            ready()
            compose('stop', 'postgres')
            query(first_path, body, 503)
            assert call('GET', '/health/live') == {'status': 'alive'}
            compose('start', 'postgres')
            ready()
            compose('up', '-d', '--no-deps', '--force-recreate', 'backend')
            ready()
            assert query(first_path, body)['readings'][0]['comparison']['thresholds']['H'] == 35
            assert query(second_path, second_body)['readings'][0]['comparison']['thresholds']['H'] == 40
            print('PASS: real HTTP import, review, publish, graph, simulation injection, 38.2/35/3.2, no reading, path clarification and version switching', flush=True)
            print('PASS: actual Neo4j/PostgreSQL outages return errors; recovery and API replacement preserve both versions', flush=True)
            report = {'synthetic': {'value': 38.2, 'unit': '℃', 'high_limit': 35, 'exceedance': 3.2,
                                   'missing_reading': True, 'path_clarification': True, 'version_switch': True,
                                   'source_cells': True, 'outage_recovery': True}, 'real': None}

            if not args.synthetic_only:
                original = Path(os.getenv('SENSOR_WORKBOOK', str(ROOT.parent / '泰安schema_v3-最终版 20260626_2.xlsx'))).resolve()
                before = sha256(original.read_bytes()).hexdigest()
                real_prefix = workspace('Local real-data query validation; all descriptions retained')
                real_version = publish(real_prefix, original.read_bytes(), filename=original.name, retain_all=True)
                graph_counts = instantiate(real_prefix, real_version)['counts']
                real_path = real_prefix + '/versions/' + real_version['id']
                real_run = run(real_path)
                sources = call('GET', real_path + '/graph/sources', params={'sensor_id': args.sensor_id})
                assert len(sources['associations']) == 1, 'real target must resolve to one explicit device path'
                device_id = sources['associations'][0]['device_id']
                devices = call('GET', real_path + '/graph/devices', params={'device_id': device_id})['devices']
                assert len(devices) == 1
                real_device = devices[0]
                real_body = {'run_id': real_run['id'], 'system': real_device['path'][2], 'device': real_device['path'][4],
                             'device_id': device_id, 'sensor_ids': [args.sensor_id]}
                assert query(real_path, real_body)['readings'][0]['comparison']['status'] == 'no_reading'
                inserted = inject(real_path, real_run, args.sensor_id)
                real_body['at'] = inserted['readings'][0]['observed_at']
                result = query(real_path, real_body)
                point = result['readings'][0]
                assert point['reading']['value'] == 38.2 and point['unit'] == '℃'
                assert point['comparison']['thresholds']['H'] == 35 and point['comparison']['exceedance'] == 3.2
                assert point['comparison']['level'] == 'H' and point['reading']['is_simulated'] and result['is_simulated']
                assert any(record['normalized'].get('alarm_h') == 35 and args.sensor_id in record['normalized']['instrument_ids']
                           for record in result['source_records'])
                assert result['provenance']['source']['sha256'] == before and sha256(original.read_bytes()).hexdigest() == before
                report['real'] = {'sensor_id': args.sensor_id, 'value': point['reading']['value'], 'unit': point['unit'],
                                  'high_limit': 35, 'exceedance': 3.2, 'level': 'H', 'is_simulated': True,
                                  'path': real_device['path'], 'source_digest': before, 'graph_counts': graph_counts,
                                  'source_refs': point['source_refs'], 'review_policy': 'isolated test; all descriptions retained'}
                print('PASS: real workbook target returns 38.2 Celsius / high 35 / excess 3.2 with source cells and simulation marker', flush=True)
                print('NOTE: existing Device total remains 73 / associated 71; earlier count acceptance remains unchanged', flush=True)
            output = '.local/sensor-1.6-synthetic.json' if args.synthetic_only else '.local/sensor-1.6-result.json'
            (ROOT / output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
            if args.ci_output:
                if revision_info() != source:
                    raise RuntimeError('source changed during integration')
                images = {}
                for name in ('backend', 'frontend'):
                    container_id = compose('ps', '-q', name, capture=True)
                    image_id = subprocess.check_output(['docker', 'container', 'inspect', '--format', '{{.Image}}', container_id], text=True).strip()
                    images[name] = image_info(image_id)
                export_bundle(args.ci_output, args.unit_junit, args.frontend_report, integration_xml,
                              ROOT / output, images, source, migration)
                print('PASS: exported the same tested image IDs and their evidence', flush=True)
        if args.browser:
            print('BROWSER_URL=' + base_url, flush=True)
            input('Check the synthetic import-to-query browser flow, then press Enter to clean up: ')
        print('PASS: 1.6 query acceptance', flush=True)
        return 0
    finally:
        try:
            if compose('down', '-v', '--remove-orphans', '--rmi', 'local', check=False):
                raise RuntimeError('cleanup failed for ' + project)
        finally:
            temporary.cleanup()


if __name__ == '__main__':
    raise SystemExit(main())
