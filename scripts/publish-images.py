"""Publish only validated image archives; remote releases require a protected trusted push."""

import argparse
import base64
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import tarfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ci_common import GateError, REPOSITORY, ROOT, image_info, trusted_push, validate_bundle, validate_images


def github_context():
    checkout = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    ref = os.getenv('GITHUB_REF', '')
    ancestor = False
    if ref.startswith('refs/tags/'):
        ancestor = subprocess.run(['git', 'merge-base', '--is-ancestor', checkout, 'refs/remotes/origin/main'], capture_output=True).returncode == 0
    return {'event': os.getenv('GITHUB_EVENT_NAME'), 'repository': os.getenv('GITHUB_REPOSITORY'), 'ref': ref,
            'protected': os.getenv('GITHUB_REF_PROTECTED') == 'true', 'commit': os.getenv('GITHUB_SHA'),
            'checkout': checkout, 'tag_on_main': ancestor}


def package_visibility(name, token):
    owner = REPOSITORY.split('/')[0]
    request = Request(f'https://api.github.com/users/{owner}/packages/container/{name}',
                      headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
                               'User-Agent': 'sensor-controller-release', 'X-GitHub-Api-Version': '2022-11-28'})
    try:
        with urlopen(request, timeout=15) as response:
            return json.load(response)['visibility']
    except HTTPError as error:
        if error.code == 404:
            return None
        raise GateError('package_visibility_unavailable') from None
    except (URLError, KeyError, ValueError):
        raise GateError('package_visibility_unavailable') from None


def local_privacy(registry, username, password):
    request = Request('http://' + registry + '/v2/')
    try:
        urlopen(request, timeout=5).close()
    except HTTPError as error:
        if error.code != 401:
            raise GateError('local_registry_auth_required') from None
    else:
        raise GateError('local_registry_auth_required')
    request.add_header('Authorization', 'Basic ' + base64.b64encode((username + ':' + password).encode()).decode())
    try:
        with urlopen(request, timeout=5) as response:
            if response.status != 200:
                raise GateError('registry_login_failed')
    except (HTTPError, URLError):
        raise GateError('registry_login_failed') from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--result', type=Path, required=True)
    parser.add_argument('--username', required=True)
    parser.add_argument('--password-env', default='GHCR_TOKEN')
    parser.add_argument('--local-registry', help='local rehearsal only, restricted to 127.0.0.1:<port>')
    args = parser.parse_args(argv)
    manifest = validate_bundle(args.bundle)
    local = args.local_registry is not None
    visibility_before = {}
    if local:
        if not re.fullmatch(r'127\.0\.0\.1:[1-9]\d{0,4}', args.local_registry) or int(args.local_registry.rsplit(':', 1)[1]) > 65535:
            raise GateError('loopback_registry_required')
        registry = args.local_registry
    else:
        if manifest['source']['kind'] != 'git' or os.getenv('GITHUB_ACTIONS') != 'true':
            raise GateError('trusted_push_required')
        context = github_context()
        if manifest['source']['kind'] != 'git' or not trusted_push(context) or context['commit'] != manifest['source']['revision']:
            raise GateError('trusted_push_required')
        registry = 'ghcr.io'
    password = os.environ.get(args.password_env, '')
    if not password:
        raise GateError('registry_credentials_missing')
    package_prefix = 'sensor-controller-' if local else 'sensor-controller-private-'
    packages = {name: package_prefix + name for name in ('backend', 'frontend')}
    if local:
        local_privacy(registry, args.username, password)
    else:
        for package in packages.values():
            visibility = package_visibility(package, password)
            visibility_before[package] = visibility
            if visibility != 'private':
                raise GateError('private_package_required')
    endpoint = os.environ.get('DOCKER_HOST') or subprocess.check_output(
        ['docker', 'context', 'inspect', '--format', '{{.Endpoints.docker.Host}}'], text=True).strip()
    report = {'source': manifest['source'], 'migration': manifest['migration'], 'mode': 'local_rehearsal' if local else 'github_release',
              'tests': manifest['tests'], 'images': {}}
    with tempfile.TemporaryDirectory(prefix='sensor-ci-auth-') as config_dir, tempfile.TemporaryDirectory(prefix='sensor-ci-anonymous-') as anonymous_dir, tempfile.TemporaryDirectory(prefix='sensor-ci-transfer-') as transfer_dir:
        child_env = dict(os.environ, DOCKER_HOST=endpoint, DOCKER_CONFIG=config_dir)
        child_env.pop('DOCKER_CONTEXT', None)
        child_env.pop(args.password_env, None)
        docker = ['docker', '--config', config_dir]
        crane = ROOT / '.local/bin/crane'
        if not crane.is_file():
            raise GateError('verified_crane_required')
        for directory in (config_dir, anonymous_dir):
            config_file = Path(directory) / 'config.json'
            config_file.write_text(json.dumps({'auths': {registry: {}}}))
            config_file.chmod(0o600)

        def command(*parts, check=True, input=None):
            result = subprocess.run([*docker, *parts], env=child_env, text=True, input=input, capture_output=True)
            if check and result.returncode:
                if local:
                    print('Local Docker diagnostic: ' + (result.stderr + result.stdout).replace(password, '[redacted]')[:1200], flush=True)
                raise GateError('docker_' + parts[0] + '_failed')
            return result

        def registry_command(*parts, check=True, input=None, anonymous=False):
            client_env = dict(child_env, DOCKER_CONFIG=anonymous_dir if anonymous else config_dir)
            result = subprocess.run([str(crane), *parts, *(['--insecure'] if local else [])], env=client_env, text=True,
                                    input=input, capture_output=True)
            if check and result.returncode:
                if local:
                    print('Local Registry diagnostic: ' + (result.stderr + result.stdout).replace(password, '[redacted]')[:1200], flush=True)
                raise GateError('registry_' + parts[0] + '_failed')
            return result

        registry_command('auth', 'login', registry, '--username', args.username, '--password-stdin', input=password + '\n')
        command('image', 'load', '-i', str(args.bundle / 'images.tar'))
        actual = {name: image_info(meta['id']) for name, meta in manifest['images'].items()}
        validate_images(actual, manifest['source'], manifest['migration'], require_config=False)
        tag = 'sha-' + manifest['source']['revision'] if manifest['source']['kind'] == 'git' else manifest['source']['revision']
        for name, package in packages.items():
            prefix = 'rehearsal' if local else REPOSITORY.split('/')[0].lower()
            repository = registry + '/' + prefix + '/' + package
            reference = repository + ':' + tag
            existing = registry_command('manifest', reference, check=False)
            if existing.returncode == 0:
                if json.loads(existing.stdout).get('config', {}).get('digest') != manifest['images'][name]['config_digest']:
                    raise GateError('immutable_sha_tag_conflict')
            elif not (not local and visibility_before[package] is None) and not re.search(r'manifest[_ ]unknown|name_unknown|no such manifest|not found|does not exist', existing.stderr + existing.stdout, re.I):
                raise GateError('registry_tag_check_failed')
            archive = Path(transfer_dir) / (name + '-push.tar')
            command('image', 'save', '-o', str(archive), actual[name]['id'])
            registry_command('push', str(archive), reference)
            image_digest = registry_command('digest', reference).stdout.strip()
            if not re.fullmatch(r'sha256:[0-9a-f]{64}', image_digest):
                raise GateError('published_digest_missing')
            if not local:
                for attempt in range(12):
                    visibility = package_visibility(package, password)
                    if visibility == 'private':
                        break
                    if visibility is not None:
                        raise GateError('private_package_required')
                    time.sleep(2)
                else:
                    raise GateError('package_visibility_unavailable')
            anonymous = registry_command('manifest', reference, check=False, anonymous=True)
            if anonymous.returncode == 0 or not re.search(r'unauthorized|denied|authentication required|401|403', anonymous.stdout + anonymous.stderr, re.I):
                raise GateError('anonymous_pull_must_be_denied')
            pulled_archive = Path(transfer_dir) / (name + '-pull.tar')
            registry_command('pull', repository + '@' + image_digest, str(pulled_archive), '--format=tarball')
            with tarfile.open(pulled_archive) as downloaded:
                entries = json.load(downloaded.extractfile('manifest.json'))
                if len(entries) != 1:
                    raise GateError('pulled_image_changed')
                config = downloaded.extractfile(entries[0]['Config']).read()
                if 'sha256:' + sha256(config).hexdigest() != manifest['images'][name]['config_digest']:
                    raise GateError('pulled_image_changed')
            command('image', 'load', '-i', str(pulled_archive))
            report['images'][name] = {'reference': reference, 'digest': image_digest,
                                     'config_id': manifest['images'][name]['config_digest'], 'tested_engine_id': actual[name]['id'],
                                     'platform': actual[name]['platform'], 'authenticated_pull': True, 'anonymous_pull_denied': True}
            if not local:
                report['images'][name]['visibility'] = visibility
            print('PASS: ' + name + ' published and pulled by digest ' + image_digest, flush=True)
    args.result.parent.mkdir(parents=True, exist_ok=True)
    args.result.write_text(json.dumps(report, indent=2) + '\n')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except GateError as error:
        print('BLOCKED: ' + str(error))
        raise SystemExit(2)
