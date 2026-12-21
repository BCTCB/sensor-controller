"""Release evidence shared by local rehearsals and GitHub Actions."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = 'BCTCB/sensor-controller'
SOURCE_URL = 'https://github.com/' + REPOSITORY
REQUIRED_REAL_TESTS = frozenset({
    'test_real_databases', 'test_postgres_rejects_published_snapshot_updates_and_deletes',
    'test_concurrent_publication_numbers_are_serialized', 'test_real_graph_filters_sharing_sources_and_old_versions',
    'test_graph_failure_rolls_back_all_batches_and_retries', 'test_concurrent_instantiation_claim_is_rejected',
    'test_real_simulation_locking_timezone_and_scope_constraints',
})
FILES = ('unit.xml', 'integration.xml', 'frontend.json', 'synthetic.json', 'images.tar')


class GateError(Exception):
    pass


def digest(path):
    hasher = sha256()
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            hasher.update(chunk)
    return hasher.hexdigest()


def junit_summary(path, *, require_real=False, allow_skips=False):
    try:
        data = Path(path).read_bytes()
        if len(data) > 8 * 1024 * 1024 or b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
            raise ValueError('unsafe_report')
        root = ElementTree.fromstring(data)
        cases = list(root.iter('testcase'))
        if root.tag not in {'testsuites', 'testsuite'} or not cases:
            raise ValueError('empty_report')
        identities = [(case.get('classname'), case.get('name')) for case in cases]
        if any(not name for _, name in identities) or len(set(identities)) != len(identities):
            raise ValueError('invalid_cases')
        for suite in root.iter():
            if suite.tag not in {'testsuites', 'testsuite'}:
                continue
            nested = list(suite.iter('testcase'))
            actual = {'tests': len(nested), 'failures': sum(case.find('failure') is not None for case in nested),
                      'errors': sum(case.find('error') is not None for case in nested),
                      'skipped': sum(case.find('skipped') is not None for case in nested)}
            for key, count in actual.items():
                if key in suite.attrib and int(suite.attrib[key]) != count:
                    raise ValueError('inconsistent_counters')
        skipped = sum(case.find('skipped') is not None for case in cases)
        failed = sum(case.find('failure') is not None or case.find('error') is not None for case in cases)
        if failed or (skipped and (require_real or not allow_skips)):
            raise ValueError('failed_or_skipped_tests')
        if allow_skips and any(case.find('skipped') is not None and case.get('name') not in REQUIRED_REAL_TESTS for case in cases):
            raise ValueError('unexpected_unit_skip')
        if require_real and not REQUIRED_REAL_TESTS <= {case.get('name') for case in cases}:
            raise ValueError('missing_real_coverage')
        return {'tests': len(cases), 'passed': len(cases) - skipped - failed, 'skipped': skipped, 'failed': failed}
    except (OSError, ValueError, ElementTree.ParseError):
        raise GateError('test_evidence_rejected') from None


def trusted_push(context):
    if (context.get('event') != 'push' or context.get('repository') != REPOSITORY
            or context.get('protected') is not True or not re.fullmatch(r'[0-9a-f]{40}', context.get('commit', ''))
            or context.get('checkout') != context.get('commit')):
        return False
    ref = context.get('ref', '')
    return ref == 'refs/heads/main' or bool(re.fullmatch(r'refs/tags/v\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?', ref)
                                           and context.get('tag_on_main') is True)


def validate_synthetic(value):
    try:
        sample = value['synthetic']
        if value['real'] is not None or (sample['value'], sample['unit'], sample['high_limit'], sample['exceedance']) != (38.2, '℃', 35, 3.2):
            raise ValueError('wrong_demo')
        if any(sample[key] is not True for key in ('missing_reading', 'path_clarification', 'version_switch', 'source_cells', 'outage_recovery')):
            raise ValueError('incomplete_demo')
    except (KeyError, TypeError, ValueError):
        raise GateError('synthetic_evidence_rejected') from None


def revision_info(root=ROOT, *, require_commit=None):
    require_commit = os.getenv('GITHUB_ACTIONS') == 'true' if require_commit is None else require_commit
    head = subprocess.run(['git', 'rev-parse', '--verify', 'HEAD'], cwd=root, capture_output=True, text=True)
    status = subprocess.run(['git', 'status', '--porcelain', '--untracked-files=all'], cwd=root, capture_output=True, text=True, check=True)
    if head.returncode == 0 and not status.stdout:
        revision = head.stdout.strip()
        if require_commit and revision != os.environ.get('GITHUB_SHA'):
            raise GateError('checkout_commit_mismatch')
        return {'kind': 'git', 'revision': revision}
    if require_commit:
        raise GateError('clean_commit_required')
    paths = subprocess.check_output(['git', 'ls-files', '--cached', '--others', '--exclude-standard', '-z'], cwd=root).decode().split('\0')
    hasher = sha256()
    for name in sorted(set(filter(None, paths))):
        path = Path(root) / name
        if path.is_symlink() or not path.is_file():
            raise GateError('unsupported_source_entry')
        hasher.update(name.encode() + b'\0' + digest(path).encode() + b'\n')
    return {'kind': 'local_snapshot', 'revision': 'local-' + hasher.hexdigest()}


def migration_head(root=ROOT):
    revisions, parents = set(), set()
    for path in (Path(root) / 'backend/migrations/versions').glob('*.py'):
        source = path.read_text()
        revisions.update(re.findall(r"^revision\s*=\s*['\"]([^'\"]+)['\"]", source, re.M))
        parents.update(re.findall(r"^down_revision\s*=\s*['\"]([^'\"]+)['\"]", source, re.M))
    heads = revisions - parents
    if len(heads) != 1:
        raise GateError('single_migration_head_required')
    return heads.pop()


def image_info(identifier):
    result = subprocess.run(['docker', 'image', 'inspect', identifier], check=True, capture_output=True, text=True)
    image = json.loads(result.stdout)[0]
    return {'id': image['Id'], 'platform': image['Os'] + '/' + image['Architecture'], 'labels': image['Config'].get('Labels') or {}}


def archive_config_digests(path, images):
    """Resolve containerd index IDs and legacy config IDs to portable config digests."""
    try:
        with tarfile.open(path) as archive:
            def read(name):
                entry = archive.getmember(name)
                if not entry.isfile() or entry.size > 4 * 1024 * 1024:
                    raise GateError('invalid_image_archive')
                return archive.extractfile(entry).read()

            entries = json.loads(read('manifest.json'))
            configurations = {}
            for entry in entries:
                raw = read(entry['Config'])
                configurations['sha256:' + sha256(raw).hexdigest()] = json.loads(raw)
            resolved = {}
            for name, image in images.items():
                identifier = image['id']
                for _ in range(4):
                    if identifier in configurations:
                        break
                    raw = read('blobs/sha256/' + identifier.removeprefix('sha256:'))
                    if 'sha256:' + sha256(raw).hexdigest() != identifier:
                        raise GateError('invalid_image_archive')
                    descriptor = json.loads(raw)
                    if 'manifests' in descriptor:
                        candidates = [item for item in descriptor['manifests'] if
                            item.get('platform', {}).get('os', '') + '/' + item.get('platform', {}).get('architecture', '') == image['platform']]
                        if len(candidates) != 1:
                            raise GateError('image_platform_ambiguous')
                        identifier = candidates[0]['digest']
                    else:
                        identifier = descriptor['config']['digest']
                else:
                    raise GateError('invalid_image_archive')
                config = configurations[identifier]
                if (config['os'] + '/' + config['architecture'] != image['platform']
                        or config.get('config', {}).get('Labels', {}) != image['labels']):
                    raise GateError('image_provenance_rejected')
                resolved[name] = identifier
            return resolved
    except (OSError, KeyError, TypeError, ValueError, tarfile.TarError):
        raise GateError('invalid_image_archive') from None


def validate_images(images, source, migration, *, require_config=True):
    if set(images) != {'backend', 'frontend'}:
        raise GateError('image_pair_required')
    for image in images.values():
        labels = image.get('labels', {})
        if (not re.fullmatch(r'sha256:[0-9a-f]{64}', image.get('id', '')) or image.get('platform') not in {'linux/amd64', 'linux/arm64'}
                or labels.get('org.opencontainers.image.revision') != source['revision']
                or labels.get('org.opencontainers.image.source') != SOURCE_URL
                or labels.get('io.sensor-controller.migration') != migration):
            raise GateError('image_provenance_rejected')
        if require_config and not re.fullmatch(r'sha256:[0-9a-f]{64}', image.get('config_digest', '')):
            raise GateError('config_digest_required')


def validate_bundle(directory, *, expected_revision=None):
    directory = Path(directory)
    try:
        manifest = json.loads((directory / 'manifest.json').read_text())
        if manifest['schema'] != 1 or set(manifest['files']) != set(FILES):
            raise ValueError('bundle_schema')
        for name in FILES:
            path = directory / name
            if path.is_symlink() or not path.is_file() or digest(path) != manifest['files'][name]:
                raise ValueError('bundle_file_changed')
        source = manifest['source']
        if source['kind'] not in {'git', 'local_snapshot'}:
            raise ValueError('source_kind')
        pattern = r'[0-9a-f]{40}' if source['kind'] == 'git' else r'local-[0-9a-f]{64}'
        if not re.fullmatch(pattern, source['revision']) or (expected_revision is not None and source['revision'] != expected_revision):
            raise ValueError('source_revision')
        unit = junit_summary(directory / 'unit.xml', allow_skips=True)
        integration = junit_summary(directory / 'integration.xml', require_real=True)
        frontend = json.loads((directory / 'frontend.json').read_text())
        if frontend.get('status') != 'passed' or frontend.get('command') != 'npm ci && npm run build' or frontend.get('source') != source:
            raise ValueError('frontend_evidence')
        validate_synthetic(json.loads((directory / 'synthetic.json').read_text()))
        validate_images(manifest['images'], source, manifest['migration'])
        configs = archive_config_digests(directory / 'images.tar', manifest['images'])
        if any(configs[name] != image['config_digest'] for name, image in manifest['images'].items()):
            raise ValueError('config_digest_changed')
        if manifest['tests'] != {'unit': unit, 'integration': integration}:
            raise ValueError('test_summary_changed')
        return manifest
    except (OSError, KeyError, TypeError, ValueError):
        raise GateError('bundle_evidence_rejected') from None


def export_bundle(directory, unit_xml, frontend_json, integration_xml, synthetic_json, images, source, migration):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    for source_path, name in [(unit_xml, 'unit.xml'), (frontend_json, 'frontend.json'),
                              (integration_xml, 'integration.xml'), (synthetic_json, 'synthetic.json')]:
        shutil.copyfile(source_path, directory / name)
    tests = {'unit': junit_summary(directory / 'unit.xml', allow_skips=True),
             'integration': junit_summary(directory / 'integration.xml', require_real=True)}
    validate_synthetic(json.loads((directory / 'synthetic.json').read_text()))
    validate_images(images, source, migration, require_config=False)
    subprocess.run(['docker', 'image', 'save', '-o', str(directory / 'images.tar'), *[images[key]['id'] for key in ('backend', 'frontend')]], check=True)
    configs = archive_config_digests(directory / 'images.tar', images)
    for name, config_digest in configs.items():
        images[name]['config_digest'] = config_digest
    manifest = {'schema': 1, 'source': source, 'migration': migration, 'tests': tests, 'images': images,
                'files': {name: digest(directory / name) for name in FILES}}
    (directory / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    validate_bundle(directory, expected_revision=source['revision'])
    return manifest
