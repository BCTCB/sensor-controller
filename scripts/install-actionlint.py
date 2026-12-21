"""Install the pinned official actionlint binary after checking its published digest."""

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
    parser.add_argument('--output', type=Path, default=ROOT / '.local/bin/actionlint')
    args = parser.parse_args()
    configuration = json.loads((ROOT / 'ci/tooling.json').read_text())['actionlint']
    architecture = {'aarch64': 'arm64', 'arm64': 'arm64', 'x86_64': 'amd64'}.get(platform.machine())
    target = platform.system().lower() + '_' + str(architecture)
    expected = configuration['checksums'][target]
    filename = 'actionlint_' + configuration['version'] + '_' + target + '.tar.gz'
    response = httpx.get('https://github.com/rhysd/actionlint/releases/download/v' + configuration['version'] + '/' + filename,
                         follow_redirects=True, timeout=60)
    response.raise_for_status()
    if sha256(response.content).hexdigest() != expected:
        raise RuntimeError('actionlint checksum mismatch')
    with tarfile.open(fileobj=BytesIO(response.content), mode='r:gz') as archive:
        binary = archive.extractfile('actionlint').read()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(binary)
    args.output.chmod(0o755)
    print('Verified actionlint ' + configuration['version'] + ' ' + target)


if __name__ == '__main__':
    main()
