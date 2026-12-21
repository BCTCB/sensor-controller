"""Rehearse CI and authenticated local image publication without writing to GitHub/GHCR."""

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from xml.etree import ElementTree

import httpx

from ci_common import ROOT, digest, junit_summary, validate_bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, help='reuse a previously verified local bundle for registry diagnostics')
    args = parser.parse_args()
    if not (ROOT / '.local/bin/crane').is_file():
        parser.error('run scripts/install-crane.py first')
    suffix = secrets.token_hex(6)
    project = 'sensor17registry' + suffix
    work = ROOT / '.local/ci/runs' / suffix
    work.mkdir(parents=True)
    print('CI rehearsal: ' + suffix, flush=True)
    if args.bundle is None:
        subprocess.run([sys.executable, '-m', 'pytest', '-q', 'backend', 'tests/test_ci.py', '--junitxml=' + str(work / 'unit.xml')], cwd=ROOT, check=True)
        junit_summary(work / 'unit.xml', allow_skips=True)
        subprocess.run([sys.executable, '-m', 'pip', 'check'], check=True)
        subprocess.run([str(ROOT / '.local/bin/actionlint'), '.github/workflows/ci.yml'], cwd=ROOT, check=True)
        subprocess.run([sys.executable, 'scripts/ci-frontend.py', '--output', str(work / 'frontend.json')], cwd=ROOT, check=True)
        bundle = work / 'bundle'
        child = dict(os.environ, SENSOR_WORKBOOK='/tmp/no-private-workbook-in-ci.xlsx')
        subprocess.run([sys.executable, 'scripts/check-query.py', '--synthetic-only', '--ci-output', str(bundle),
                        '--unit-junit', str(work / 'unit.xml'), '--frontend-report', str(work / 'frontend.json')], cwd=ROOT, env=child, check=True)
    else:
        bundle = args.bundle.resolve()
    manifest = validate_bundle(bundle)
    print('PASS: all CI stages and zero-skip integration evidence', flush=True)
    registry_image = 'registry:3.0.0'
    expected = json.loads((ROOT / 'ci/base-images.json').read_text())[registry_image]
    inspected = subprocess.run(['docker', 'image', 'inspect', registry_image], capture_output=True, text=True)
    if inspected.returncode:
        subprocess.run(['docker', 'pull', registry_image + '@' + expected], check=True)
        inspected = subprocess.run(['docker', 'image', 'inspect', registry_image + '@' + expected], capture_output=True, text=True, check=True)
    image = json.loads(inspected.stdout)[0]
    if not any(reference.endswith('@' + expected) for reference in image['RepoDigests']):
        raise RuntimeError('registry image digest mismatch')
    username, password = 'ci', secrets.token_hex(24)
    env = dict(os.environ, SENSOR_CI_REGISTRY_PASSWORD=password)
    volume = project + '-data'
    container = None
    created_volume = False
    loaded_ids = [image['id'] for image in manifest['images'].values()]
    preexisting_images = set(subprocess.check_output(['docker', 'image', 'ls', '-aq', '--no-trunc'], text=True).split())
    local_refs = []
    address = None
    with tempfile.TemporaryDirectory(prefix='sensor17-auth-') as directory:
        auth = Path(directory)
        encoded = subprocess.run(['htpasswd', '-Bni', username], input=password + '\n', capture_output=True, text=True, check=True).stdout
        (auth / 'htpasswd').write_text(encoded)
        (auth / 'htpasswd').chmod(0o600)
        try:
            subprocess.run(['docker', 'volume', 'create', '--label', 'io.sensor-controller.ci=' + project, volume], check=True, capture_output=True)
            created_volume = True
            container = subprocess.check_output(['docker', 'run', '-d', '--name', project,
                '--label', 'io.sensor-controller.ci=' + project, '-p', '127.0.0.1::5000',
                '-v', volume + ':/var/lib/registry', '-v', str(auth) + ':/auth:ro',
                '-e', 'REGISTRY_AUTH=htpasswd', '-e', 'REGISTRY_AUTH_HTPASSWD_REALM=SensorCI',
                '-e', 'REGISTRY_AUTH_HTPASSWD_PATH=/auth/htpasswd', image['Id']], text=True).strip()
            address = subprocess.check_output(['docker', 'port', container, '5000/tcp'], text=True).strip()
            assert re.fullmatch(r'127\.0\.0\.1:\d+', address)
            url = 'http://' + address
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                try:
                    if httpx.get(url + '/v2/', timeout=2).status_code == 401:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.25)
            else:
                raise RuntimeError('private local registry not ready')
            with httpx.Client(base_url=url, auth=(username, password), timeout=10) as client:
                def catalog():
                    response = client.get('/v2/_catalog')
                    response.raise_for_status()
                    return response.json()['repositories']

                assert catalog() == []
                trials = []
                for mode in ('failure', 'skipped'):
                    fixture = work / ('controlled_' + mode + '.py')
                    code = 'def test_controlled_failure():\n    assert False, "controlled CI failure"\n' if mode == 'failure' else 'import pytest\ndef test_controlled_skip():\n    pytest.skip("controlled CI skip")\n'
                    fixture.write_text(code)
                    produced = work / (mode + '.xml')
                    tested = subprocess.run([sys.executable, '-m', 'pytest', '-q', str(fixture), '--junitxml=' + str(produced)], cwd=ROOT, capture_output=True, text=True)
                    assert tested.returncode == (1 if mode == 'failure' else 0)
                    trial = work / ('bundle-' + mode)
                    trial.mkdir()
                    for path in bundle.iterdir():
                        if path.name == 'images.tar':
                            os.link(path, trial / path.name)
                        else:
                            shutil.copyfile(path, trial / path.name)
                    original = ElementTree.parse(trial / 'integration.xml')
                    suite = original.getroot().find('testsuite')
                    for case in ElementTree.parse(produced).getroot().iter('testcase'):
                        suite.append(deepcopy(case))
                    cases = list(suite.iter('testcase'))
                    counts = {'tests': len(cases), 'failures': sum(case.find('failure') is not None for case in cases),
                              'errors': sum(case.find('error') is not None for case in cases),
                              'skipped': sum(case.find('skipped') is not None for case in cases)}
                    for key, count in counts.items():
                        suite.set(key, str(count))
                    original.write(trial / 'integration.xml', encoding='utf-8', xml_declaration=True)
                    altered = json.loads((trial / 'manifest.json').read_text())
                    altered['files']['integration.xml'] = digest(trial / 'integration.xml')
                    (trial / 'manifest.json').write_text(json.dumps(altered))
                    blocked = subprocess.run([sys.executable, 'scripts/publish-images.py', '--bundle', str(trial), '--result', str(work / (mode + '-release.json')),
                        '--username', username, '--password-env', 'SENSOR_CI_REGISTRY_PASSWORD', '--local-registry', address], cwd=ROOT, env=env, capture_output=True, text=True)
                    assert blocked.returncode == 2 and 'test_evidence_rejected' in blocked.stdout
                    assert catalog() == []
                    trials.append({'case': mode, 'publisher_exit': blocked.returncode, 'published_repositories': 0})
                    print('PASS: ' + mode + ' blocks publication; registry remains empty', flush=True)
                result_path = work / 'release.json'
                subprocess.run([sys.executable, 'scripts/publish-images.py', '--bundle', str(bundle), '--result', str(result_path),
                    '--username', username, '--password-env', 'SENSOR_CI_REGISTRY_PASSWORD', '--local-registry', address], cwd=ROOT, env=env, check=True)
                released = json.loads(result_path.read_text())
                assert len(catalog()) == 2 and all(item['anonymous_pull_denied'] and item['authenticated_pull'] for item in released['images'].values())
                local_refs = [item['reference'] for item in released['images'].values()]
                for item in released['images'].values():
                    local_refs.append(item['reference'].rsplit(':', 1)[0] + '@' + item['digest'])
                report = {'local_only': True, 'rehearsal_project': project, 'work_directory': str(work.relative_to(ROOT)),
                          'source': manifest['source'], 'migration': manifest['migration'], 'tests': manifest['tests'],
                          'blocked_trials': trials, 'release': released, 'remote_github_run': None, 'remote_ghcr_release': None}
                (ROOT / '.local/sensor-1.7-result.json').write_text(json.dumps(report, indent=2) + '\n')
                print('PASS: local private registry push/pull; no remote publication', flush=True)
        finally:
            if container:
                subprocess.run(['docker', 'container', 'rm', '-f', container], check=True, capture_output=True)
            if created_volume:
                subprocess.run(['docker', 'volume', 'rm', volume], check=True, capture_output=True)
            for reference in local_refs:
                subprocess.run(['docker', 'image', 'rm', reference], capture_output=True)
            if address:
                for identifier in loaded_ids:
                    existing = subprocess.run(['docker', 'image', 'inspect', identifier], capture_output=True, text=True)
                    if existing.returncode == 0:
                        data = json.loads(existing.stdout)[0]
                        for reference in (data.get('RepoTags') or []) + (data.get('RepoDigests') or []):
                            if reference.startswith(address + '/rehearsal/sensor-controller-'):
                                subprocess.run(['docker', 'image', 'rm', reference], capture_output=True)
            for identifier in loaded_ids:
                if identifier not in preexisting_images:
                    subprocess.run(['docker', 'image', 'rm', identifier], capture_output=True)
            owned = subprocess.check_output(['docker', 'image', 'ls', '-aq', '--no-trunc',
                '--filter', 'label=org.opencontainers.image.source=https://github.com/BCTCB/sensor-controller',
                '--filter', 'label=org.opencontainers.image.revision=' + manifest['source']['revision']], text=True).split()
            for identifier in set(owned) - preexisting_images:
                subprocess.run(['docker', 'image', 'rm', identifier], capture_output=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
