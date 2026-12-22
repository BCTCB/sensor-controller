from copy import deepcopy
import json
from io import BytesIO
import importlib.util
import subprocess
import sys
import tarfile
from hashlib import sha256
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, ElementTree

import pytest

import yaml

from scripts.ci_common import FILES, GateError, REQUIRED_REAL_TESTS, ROOT, SOURCE_URL, digest, junit_summary, trusted_push, validate_bundle, validate_synthetic


def report(path, *, failure=False, skipped=False, required=True):
    root = Element('testsuites')
    suite = SubElement(root, 'testsuite', tests='1', failures='0', errors='0', skipped='0')
    names = sorted(REQUIRED_REAL_TESTS) if required else ['test_unit']
    for name in names:
        item = SubElement(suite, 'testcase', name=name, classname='backend.tests')
        if failure:
            SubElement(item, 'failure', message='controlled test failure')
        if skipped:
            SubElement(item, 'skipped', message='controlled database skip')
    suite.set('tests', str(len(names)))
    suite.set('failures', str(len(names) if failure else 0))
    suite.set('skipped', str(len(names) if skipped else 0))
    ElementTree(root).write(path, encoding='utf-8', xml_declaration=True)
    return path


def test_real_test_gate_checks_individual_cases_and_required_coverage(tmp_path):
    path = report(tmp_path / 'tests.xml')
    assert junit_summary(path, require_real=True)['passed'] == len(REQUIRED_REAL_TESTS)
    for failure, skipped in [(True, False), (False, True)]:
        report(path, failure=failure, skipped=skipped)
        with pytest.raises(GateError):
            junit_summary(path, require_real=True)
    report(path, required=False)
    with pytest.raises(GateError):
        junit_summary(path, require_real=True)


def test_skip_cannot_be_hidden_by_zero_suite_counters(tmp_path):
    path = report(tmp_path / 'tests.xml', skipped=True)
    value = path.read_text().replace('skipped="' + str(len(REQUIRED_REAL_TESTS)) + '"', 'skipped="0"')
    path.write_text(value)
    with pytest.raises(GateError):
        junit_summary(path, require_real=True)


def test_unit_profile_only_defers_known_real_database_cases(tmp_path):
    path = report(tmp_path / 'tests.xml', skipped=True)
    assert junit_summary(path, allow_skips=True)['skipped'] == len(REQUIRED_REAL_TESTS)
    report(path, skipped=True, required=False)
    with pytest.raises(GateError):
        junit_summary(path, allow_skips=True)


@pytest.mark.parametrize('content', ['<testsuites/>', '<broken', '<testsuite tests="20"/>', '<!DOCTYPE x><testsuite/>'])
def test_missing_empty_or_invalid_reports_cannot_pass(tmp_path, content):
    path = tmp_path / 'tests.xml'
    path.write_text(content)
    with pytest.raises(GateError):
        junit_summary(path, require_real=True)


def context(**extra):
    return dict(event='push', repository='BCTCB/sensor-controller', ref='refs/heads/main', protected=True,
                commit='a' * 40, checkout='a' * 40, tag_on_main=False, **extra)


@pytest.mark.parametrize('updates', [
    {'event': 'pull_request'}, {'event': 'pull_request_target'}, {'event': 'workflow_dispatch'},
    {'repository': 'another/sensor-controller'}, {'ref': 'refs/heads/feature'}, {'protected': False},
    {'protected': 'false'}, {'checkout': 'b' * 40}, {'commit': 'main'},
    {'ref': 'refs/tags/v1.0.0', 'tag_on_main': False}, {'ref': 'refs/tags/vnot-a-release', 'tag_on_main': True},
])
def test_only_trusted_protected_pushes_can_publish(updates):
    value = context()
    value.update(updates)
    assert not trusted_push(value)


def test_protected_main_and_release_tag_can_publish():
    assert trusted_push(context())
    value = context()
    value.update(ref='refs/tags/v1.2.3-rc.1', tag_on_main=True)
    assert trusted_push(value)


def synthetic():
    return {'synthetic': {'value': 38.2, 'unit': '℃', 'high_limit': 35, 'exceedance': 3.2,
                           'missing_reading': True, 'path_clarification': True, 'version_switch': True,
                           'source_cells': True, 'outage_recovery': True}, 'real': None}


def test_demo_evidence_is_required_and_must_be_synthetic():
    validate_synthetic(synthetic())
    for key in ('missing_reading', 'path_clarification', 'version_switch', 'source_cells', 'outage_recovery'):
        value = deepcopy(synthetic())
        value['synthetic'][key] = False
        with pytest.raises(GateError):
            validate_synthetic(value)
    with pytest.raises(GateError):
        validate_synthetic(dict(synthetic(), real={'private': 'not for CI'}))


def bundle(tmp_path, kind='manifest'):
    report(tmp_path / 'unit.xml', required=False)
    report(tmp_path / 'integration.xml')
    source = {'kind': 'local_snapshot', 'revision': 'local-' + 'a' * 64}
    frontend = {'status': 'passed', 'command': 'npm ci && npm run build', 'source': source}
    (tmp_path / 'frontend.json').write_text(json.dumps(frontend))
    (tmp_path / 'synthetic.json').write_text(json.dumps(synthetic()))
    labels = {'org.opencontainers.image.revision': source['revision'], 'org.opencontainers.image.source': SOURCE_URL,
              'io.sensor-controller.migration': '0003_simulation'}
    images, entries, blobs = {}, [], {}
    for name in ('backend', 'frontend'):
        config = json.dumps({'os': 'linux', 'architecture': 'amd64', 'config': {'Labels': labels, 'Env': ['COMPONENT=' + name]},
                             'rootfs': {'type': 'layers', 'diff_ids': []}}).encode()
        config_digest = 'sha256:' + sha256(config).hexdigest()
        descriptor = json.dumps({'schemaVersion': 2, 'config': {'digest': config_digest}, 'layers': []}).encode()
        engine_id = 'sha256:' + sha256(descriptor).hexdigest()
        blobs['blobs/sha256/' + config_digest[7:]] = config
        blobs['blobs/sha256/' + engine_id[7:]] = descriptor
        if kind == 'legacy':
            engine_id = config_digest
        elif kind in ('index', 'ambiguous'):
            children = [{'digest': engine_id, 'platform': {'os': 'linux', 'architecture': 'amd64'}}]
            if kind == 'ambiguous':
                children *= 2
            index = json.dumps({'schemaVersion': 2, 'manifests': children}).encode()
            engine_id = 'sha256:' + sha256(index).hexdigest()
            blobs['blobs/sha256/' + engine_id[7:]] = index
        entries.append({'Config': 'blobs/sha256/' + config_digest[7:], 'RepoTags': None, 'Layers': []})
        images[name] = {'id': engine_id, 'config_digest': config_digest, 'platform': 'linux/amd64', 'labels': labels}
    blobs['manifest.json'] = json.dumps(entries).encode()
    with tarfile.open(tmp_path / 'images.tar', 'w') as archive:
        for name, raw in blobs.items():
            member = tarfile.TarInfo(name)
            member.size = len(raw)
            archive.addfile(member, BytesIO(raw))
    value = {'schema': 1, 'source': source, 'migration': '0003_simulation',
             'tests': {'unit': junit_summary(tmp_path / 'unit.xml', allow_skips=True),
                       'integration': junit_summary(tmp_path / 'integration.xml', require_real=True)},
             'images': images,
             'files': {name: digest(tmp_path / name) for name in FILES}}
    (tmp_path / 'manifest.json').write_text(json.dumps(value))
    return value


def test_bundle_is_bound_to_reports_images_and_revision(tmp_path):
    value = bundle(tmp_path)
    assert validate_bundle(tmp_path)['source'] == value['source']
    with pytest.raises(GateError):
        validate_bundle(tmp_path, expected_revision='b' * 40)
    (tmp_path / 'images.tar').write_bytes(b'changed archive')
    with pytest.raises(GateError):
        validate_bundle(tmp_path)


@pytest.mark.parametrize('kind', ['legacy', 'index'])
def test_archive_identity_supports_legacy_ids_and_containerd_indexes(tmp_path, kind):
    value = bundle(tmp_path, kind=kind)
    result = validate_bundle(tmp_path)
    assert result['images']['backend']['config_digest'] == value['images']['backend']['config_digest']
    assert (result['images']['backend']['id'] == result['images']['backend']['config_digest']) == (kind == 'legacy')


def test_archive_refuses_multiple_matching_runtime_platforms(tmp_path):
    bundle(tmp_path, kind='ambiguous')
    with pytest.raises(GateError):
        validate_bundle(tmp_path)


@pytest.mark.parametrize('stage', ['unit.xml', 'integration.xml', 'frontend.json', 'synthetic.json'])
def test_bundle_cannot_omit_a_stage(tmp_path, stage):
    bundle(tmp_path)
    (tmp_path / stage).unlink()
    with pytest.raises(GateError):
        validate_bundle(tmp_path)


def test_matching_file_hash_cannot_hide_failed_frontend(tmp_path):
    value = bundle(tmp_path)
    frontend = json.loads((tmp_path / 'frontend.json').read_text())
    frontend['status'] = 'failed'
    (tmp_path / 'frontend.json').write_text(json.dumps(frontend))
    value['files']['frontend.json'] = digest(tmp_path / 'frontend.json')
    (tmp_path / 'manifest.json').write_text(json.dumps(value))
    with pytest.raises(GateError):
        validate_bundle(tmp_path)


def test_matching_file_hash_cannot_hide_skipped_database_cases(tmp_path):
    value = bundle(tmp_path)
    report(tmp_path / 'integration.xml', skipped=True)
    value['files']['integration.xml'] = digest(tmp_path / 'integration.xml')
    (tmp_path / 'manifest.json').write_text(json.dumps(value))
    with pytest.raises(GateError):
        validate_bundle(tmp_path)


def test_local_snapshot_is_rejected_before_remote_credentials_or_registry_access(tmp_path):
    bundle(tmp_path)
    result = subprocess.run([sys.executable, str(ROOT / 'scripts/publish-images.py'), '--bundle', str(tmp_path),
                             '--username', 'ci', '--result', str(tmp_path / 'release.json')], capture_output=True, text=True)
    assert result.returncode == 2 and 'trusted_push_required' in result.stdout
    assert not (tmp_path / 'release.json').exists()


@pytest.mark.parametrize('visibility', [(None, 'private'), ('private', None), ('public', 'private'),
                                        ('private', 'public'), ('internal', 'private'), ('private', 'private')])
def test_remote_publisher_requires_two_existing_private_packages(tmp_path, monkeypatch, visibility):
    monkeypatch.syspath_prepend(str(ROOT / 'scripts'))
    spec = importlib.util.spec_from_file_location('sensor_ci_publisher', ROOT / 'scripts/publish-images.py')
    publisher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(publisher)
    revision = '1' * 40
    monkeypatch.setattr(publisher, 'validate_bundle', lambda directory: {'source': {'kind': 'git', 'revision': revision}})
    monkeypatch.setattr(publisher, 'github_context', lambda: {'event': 'push', 'repository': 'BCTCB/sensor-controller',
        'ref': 'refs/heads/main', 'protected': True, 'commit': revision, 'checkout': revision})
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    monkeypatch.setenv('GHCR_TOKEN', 'controlled-fixture-no-real-credential')
    monkeypatch.delenv('DOCKER_HOST', raising=False)
    values = dict(zip(('sensor-controller-private-backend', 'sensor-controller-private-frontend'), visibility))
    monkeypatch.setattr(publisher, 'package_visibility', lambda name, token: values[name])

    def docker_phase(*args, **kwargs):
        raise RuntimeError('both_private_packages_verified')

    monkeypatch.setattr(publisher.subprocess, 'check_output', docker_phase)
    arguments = ['--bundle', str(tmp_path), '--username', 'ci', '--result', str(tmp_path / 'release.json')]
    if visibility == ('private', 'private'):
        with pytest.raises(RuntimeError, match='both_private_packages_verified'):
            publisher.main(arguments)
    else:
        with pytest.raises(publisher.GateError, match='private_package_required'):
            publisher.main(arguments)
    assert not (tmp_path / 'release.json').exists()


def test_workflow_separates_untrusted_checks_from_protected_publication():
    value = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())
    assert set(value['on']) == {'push', 'pull_request', 'workflow_dispatch'}
    assert value['permissions'] == {'contents': 'read'}
    jobs = value['jobs']
    assert set(jobs['publish']['needs']) == {'backend', 'frontend', 'integration'}
    assert jobs['publish']['environment'] == 'private-images'
    condition = jobs['publish']['if']
    for required in ["github.event_name == 'push'", "github.repository == 'BCTCB/sensor-controller'", 'github.ref_protected',
                     "needs.backend.result == 'success'", "needs.frontend.result == 'success'", "needs.integration.result == 'success'",
                     "vars.ENABLE_IMAGE_PUBLISH == 'true'"]:
        assert required in condition
    for name, job in jobs.items():
        if name != 'publish':
            assert job.get('permissions', {}).get('packages') != 'write'
        for step in job['steps']:
            if 'uses' in step:
                assert len(step['uses'].rsplit('@', 1)[1]) == 40
            if step.get('uses', '').startswith('actions/checkout@'):
                assert step['with']['persist-credentials'] is False
    publish_commands = '\n'.join(step.get('run', '') for step in jobs['publish']['steps'])
    assert 'docker build' not in publish_commands
    assert 'publish-images.py' in publish_commands
    integration_commands = '\n'.join(step.get('run', '') for step in jobs['integration']['steps'])
    assert '--synthetic-only' in integration_commands and '--ci-output' in integration_commands


def test_all_base_image_inputs_are_digest_pinned():
    pins = json.loads((ROOT / 'ci/base-images.json').read_text())
    for name in ['backend/Dockerfile', 'frontend/Dockerfile']:
        for line in (ROOT / name).read_text().splitlines():
            if line.startswith('FROM '):
                reference = line.split()[1]
                image, expected = reference.split('@')
                assert pins[image] == expected
    compose = yaml.safe_load((ROOT / 'compose.yaml').read_text())
    for name in ('postgres', 'neo4j'):
        image, expected = compose['services'][name]['image'].split('@')
        assert pins[image] == expected
