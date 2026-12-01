"""Load the base-side current selector without shadowing candidate tool packages."""
import argparse
import hashlib
import os
from pathlib import Path
import sys
import tempfile

import pytest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trusted-shard-plan', type=Path, required=True)
    args, pytest_args = parser.parse_known_args()
    raw = args.trusted_shard_plan.read_bytes()
    if hashlib.sha256(raw).hexdigest() != os.environ['RISK_SHA256']:
        raise ValueError('current execution risk plan issuer digest mismatch')
    sys.path.insert(0, str(Path.cwd()))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    with tempfile.TemporaryDirectory(prefix='factorlab-current-plan-') as temporary:
        sealed = Path(temporary) / 'plan.json'
        sealed.write_bytes(raw)
        os.environ['FACTORLAB_CURRENT_PLAN'] = str(sealed)
        return pytest.main(['-p', 'trusted_current_plugin', *pytest_args])


if __name__ == '__main__':
    raise SystemExit(main())
