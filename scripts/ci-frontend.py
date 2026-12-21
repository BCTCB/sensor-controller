"""Write frontend success evidence only after a clean locked install and standard build."""

import argparse
import json
from pathlib import Path
import subprocess

from ci_common import ROOT, revision_info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    source = revision_info()
    for command in (['npm', 'ci', '--no-audit', '--no-fund'], ['npm', 'run', 'build']):
        subprocess.run(command, cwd=ROOT / 'frontend', check=True)
    if revision_info() != source:
        raise RuntimeError('source changed during frontend build')
    value = {'status': 'passed', 'command': 'npm ci && npm run build', 'source': source,
             'node': subprocess.check_output(['node', '--version'], text=True).strip(),
             'npm': subprocess.check_output(['npm', '--version'], text=True).strip()}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(value, indent=2) + '\n')


if __name__ == '__main__':
    main()
