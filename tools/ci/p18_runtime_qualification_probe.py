"""Exercise exact host-recovery qualification against a saved paired package probe."""
import argparse
from copy import deepcopy
import json
from pathlib import Path

from factorlab.trading.storage import decode
from tools.migrate_p16_04_runtime import HOST_RECOVERY_SOURCE_PAIRS, qualify


def check(proof, stage):
    qualify(proof['previous'], proof['candidate'], proof['previous']['manifest'],
            set(proof['previous_closure']), set(proof['candidate_closure']), stage=stage)


def exercise(proof, *, stage='host-recovery'):
    check(proof, stage)
    cases = []
    for module in HOST_RECOVERY_SOURCE_PAIRS:
        changed = deepcopy(proof)
        changed['candidate']['sources'][module] = 'unqualified-source'
        cases.append(('source:' + module, changed))
    changed = deepcopy(proof)
    changed['candidate']['dependencies']['unqualified-native-library'] = 'different-bytes'
    cases.append(('dependency-bytes', changed))
    changed = deepcopy(proof)
    changed['candidate']['interpreter']['unqualified-interpreter'] = 'different-bytes'
    cases.append(('interpreter-bytes', changed))
    changed = deepcopy(proof)
    changed['candidate']['binding']['package_id'] = 'different-package'
    cases.append(('package-binding', changed))
    changed = deepcopy(proof)
    changed['candidate_closure'].append('factorlab.integrations.binance_futures_trading.demo_history_warmup')
    cases.append(('compute-closure', changed))
    for field, value in [('package_id', 'different-package'),
                         ('dependencies', ['numpy==2.4.6', 'pandas==3.1.0'])]:
        changed = deepcopy(proof)
        for side in ('previous', 'candidate'):
            changed[side]['manifest'][field] = value
        cases.append(('manifest:' + field, changed))
    changed = deepcopy(proof)
    for side in ('previous', 'candidate'):
        changed[side]['manifest']['requirements']['data']['data_types'].append('funding_forecast')
    cases.append(('forecast-declaration', changed))
    rejected = []
    for name, changed in cases:
        try:
            check(changed, stage)
        except ValueError:
            rejected.append(name)
        else:
            raise AssertionError('unqualified mutation accepted: ' + name)
    return dict(qualified_package_id=proof['previous']['manifest']['package_id'],
                rejected_mutations=rejected, admission_written=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--proof', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = exercise(decode(json.loads(args.proof.read_text())))
    args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
