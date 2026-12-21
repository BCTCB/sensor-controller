"""Isolated 1.1b acceptance; only generated test containers and volumes are removed."""

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]

PERSISTENCE_CHECK = r'''
import os
from pathlib import Path
import sys
from neo4j import GraphDatabase
from sqlalchemy import create_engine
from backend.main import postgres_url

mode, marker = sys.argv[1:]
sample = Path(os.environ['UPLOAD_DIR']) / 'container-acceptance.txt'
with create_engine(postgres_url()).begin() as connection:
    if mode == 'seed':
        connection.exec_driver_sql('CREATE TABLE container_acceptance (marker text PRIMARY KEY)')
        connection.exec_driver_sql('INSERT INTO container_acceptance VALUES (%s)', (marker,))
    assert connection.exec_driver_sql('SELECT marker FROM container_acceptance').scalars().all() == [marker]
with GraphDatabase.driver(
    f"bolt://{os.environ['NEO4J_HOST']}:{os.environ['NEO4J_PORT']}",
    auth=('neo4j', os.environ['NEO4J_PASSWORD']),
) as driver, driver.session(database='neo4j') as session:
    if mode == 'seed':
        session.run('CREATE (:ContainerAcceptance {marker: $marker})', marker=marker).consume()
    records = session.run('MATCH (n:ContainerAcceptance) RETURN n.marker AS marker').value()
    assert records == [marker]
if mode == 'seed':
    sample.write_text(marker + '\n')
assert sample.read_text() == marker + '\n'
print('PASS: synthetic PostgreSQL row, Neo4j node and upload sample (' + mode + ')', flush=True)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser', action='store_true', help='pause for a real browser check before cleanup')
    args = parser.parse_args()
    if args.browser and not sys.stdin.isatty():
        parser.error('--browser requires an interactive terminal')

    project = 'sensor11bcheck' + secrets.token_hex(6)
    env = dict(os.environ, COMPOSE_FILE=str(ROOT / 'compose.yaml'),
               COMPOSE_PROJECT_NAME=project, COMPOSE_PROFILES='app',
               POSTGRES_USER='sensor', POSTGRES_DB='sensor',
               POSTGRES_PASSWORD=secrets.token_hex(18), NEO4J_PASSWORD=secrets.token_hex(18),
               POSTGRES_PORT='0', NEO4J_PORT='0', HTTP_PORT='0')

    def run(command, *, capture=False, input=None, check=True):
        result = subprocess.run(command, cwd=ROOT, env=env, text=True, input=input,
                                stdout=subprocess.PIPE if capture else None, check=check)
        return result.stdout.strip() if capture else result.returncode

    def compose(*arguments, **kwargs):
        return run(['docker', 'compose', '--profile', 'app', *arguments], **kwargs)

    def frontend_url():
        address = compose('port', 'frontend', '8080', capture=True)
        assert re.fullmatch(r'127\.0\.0\.1:\d+', address), 'unexpected HTTP publication address'
        print('HTTP_URL=http://' + address, flush=True)
        return 'http://' + address

    def request(path):
        try:
            response = urlopen(base_url + path, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            payload = response.read().decode()
            content_type = response.headers.get('Content-Type', '')
            return response.status, json.loads(payload) if 'application/json' in content_type else payload

    def health(postgres=True, neo4j=True):
        expected = {'postgresql': postgres, 'neo4j': neo4j}
        deadline = time.monotonic() + 180
        last = None
        while time.monotonic() < deadline:
            try:
                assert request('/health/live') == (200, {'status': 'alive'})
                last = request('/health/ready')
                if last == (200 if all(expected.values()) else 503,
                            {'status': 'ready' if all(expected.values()) else 'unavailable',
                             'dependencies': expected}):
                    print(f'PASS: proxied liveness and readiness {last}', flush=True)
                    return
            except (URLError, TimeoutError, ConnectionError, ValueError, AssertionError) as error:
                last = type(error).__name__
            time.sleep(1)
        raise AssertionError(f'health timeout: {last}')

    def stop(signum, frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    run(['docker', 'info', '--format', 'Docker Engine {{.ServerVersion}}'])
    compose('config', '-q')
    print('Isolated project: ' + project, flush=True)
    try:
        compose('build', '--no-cache', 'backend', 'frontend')
        compose('up', '-d')
        base_url = frontend_url()
        health()

        status, page = request('/')
        assert status == 200 and '<title>传感器工程台' in page
        assets = re.findall(r'(?:src|href)="(/assets/[^\"]+)"', page)
        assert assets and all(request(path)[0] == 200 for path in assets)
        assert request('/assets/not-present.js')[0] == 404
        assert request('/.env')[0] == 404
        assert request('/api/not-implemented?check=proxy') == (404, {'detail': 'Not Found'})
        compose('exec', '-T', 'frontend', 'nginx', '-t')
        print('PASS: HTML, built assets, API forwarding, missing assets and hidden-file handling', flush=True)

        compose('exec', '-T', 'backend', 'python', '--version')
        compose('exec', '-T', 'backend', 'python', '-m', 'pip', 'check')
        compose('exec', '-T', 'frontend', 'nginx', '-v')
        compose('exec', '-T', '-e', 'RUN_DB_TESTS=1', 'backend', 'python', '-m', 'pytest',
                '-q', '-o', 'cache_dir=/tmp/pytest-cache', 'backend')
        compose('exec', '-T', 'backend', 'python', '-m', 'alembic', 'current')
        for service in ('postgres', 'neo4j'):
            compose('stop', service)
            health(postgres=service != 'postgres', neo4j=service != 'neo4j')
            compose('start', service)
            health()

        services = ('backend', 'frontend', 'postgres', 'neo4j')
        before = {service: compose('ps', '-q', service, capture=True) for service in services}
        marker = secrets.token_hex(12)
        compose('exec', '-T', 'backend', 'python', '-', 'seed', marker, input=PERSISTENCE_CHECK)
        compose('up', '-d', '--build', '--force-recreate', '--no-deps', 'backend', 'frontend')
        # Docker allocates a new host port when a publication of port 0 is recreated.
        base_url = frontend_url()
        health()
        after = {service: compose('ps', '-q', service, capture=True) for service in services}
        assert all(before[service] != after[service] for service in ('backend', 'frontend'))
        assert all(before[service] == after[service] for service in ('postgres', 'neo4j'))
        compose('exec', '-T', 'backend', 'python', '-', 'verify', marker, input=PERSISTENCE_CHECK)
        assert request('/')[0] == 200
        print('PASS: only application containers replaced; database containers and persisted samples retained', flush=True)

        run(['bash', 'scripts/check-dbs.sh'])
        print('PASS: 1.1 independent dual-database regression', flush=True)
        if args.browser:
            print('BROWSER_URL=' + base_url, flush=True)
            input('Check the rendered page and refresh button in a browser, then press Enter to clean up: ')
        print('PASS: 1.1b automated container acceptance', flush=True)
    finally:
        result = compose('down', '-v', '--remove-orphans', '--rmi', 'local', check=False)
        if result:
            raise RuntimeError('test cleanup failed for project ' + project)


if __name__ == '__main__':
    main()
