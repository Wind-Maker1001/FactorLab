"""Build the exact turnover consumer repair without rebuilding frozen research artifacts."""
import argparse
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from factorlab.strategies.package import build_package, install_package, read_package
from factorlab.strategies.package_recovery import qualify_funding_carry_missing_turnover


def build(original, runtime, destination, *, code_commit):
    manifest, payload = read_package(original)
    candidate = deepcopy(manifest)
    candidate['code_commit'] = code_commit
    nullable = manifest['package_id'] == '1c3f1328a1aff8b16ba3f070f3eff7b1cc5ca2a4496eb01d9d1c84e12393da74'
    candidate['requirements']['data'][
        'historical_nullable_bar_fields' if nullable else 'required_bar_fields'] = ['quote_volume']
    payload['runtime.py'] = Path(runtime).read_text(encoding='utf-8').encode()
    with TemporaryDirectory(prefix='funding-turnover-repair-') as temporary:
        source = Path(temporary) / 'source'
        for name, data in payload.items():
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        archive = Path(temporary) / 'candidate.zip'
        result = build_package(source, candidate, archive)
        installed, _ = install_package(archive, Path(temporary) / 'releases')
        qualification = qualify_funding_carry_missing_turnover(original, installed)
        with Path(destination).open('xb') as output:
            output.write(archive.read_bytes())
    return dict(package_id=result['package_id'], qualification=qualification)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--original', type=Path, required=True)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--destination', type=Path, required=True)
    parser.add_argument('--code-commit', required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.original, args.runtime, args.destination, code_commit=args.code_commit), sort_keys=True))
