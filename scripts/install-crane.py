"""Install the fixed official native Registry client after checksum verification."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import platform
import tarfile

import httpx


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / '.local/bin/crane')
    args = parser.parse_args()
    config = json.loads((ROOT / 'ci/tooling.json').read_text())['crane']
    architecture = {'aarch64': 'arm64', 'arm64': 'arm64', 'x86_64': 'amd64'}.get(platform.machine())
    target = platform.system().lower() + '_' + str(architecture)
    asset = config['assets'][target]
    url = 'https://github.com/google/go-containerregistry/releases/download/v' + config['version'] + '/' + asset['name']
    response = httpx.get(url, follow_redirects=True, timeout=60)
    response.raise_for_status()
    if sha256(response.content).hexdigest() != asset['sha256']:
        raise RuntimeError('crane checksum mismatch')
    with tarfile.open(fileobj=BytesIO(response.content), mode='r:gz') as archive:
        binary = archive.extractfile('crane').read()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(binary)
    args.output.chmod(0o755)
    print('Verified crane ' + config['version'] + ' ' + target)


if __name__ == '__main__':
    main()
