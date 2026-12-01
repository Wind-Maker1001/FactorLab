"""Execute module tests in independently installed minimal runtime environments."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import venv

from environment import ROOT, install_command

TARGETS = {
    'runtime-binance': ['tests/integrations/test_binance_futures_trading.py',
                        'tests/integrations/test_binance_equity_trading_core.py'],
    'runtime-alpaca': ['tests/integrations/test_alpaca_execution.py',
                       'tests/integrations/test_alpaca_stream.py'],
    'runtime-cloud': ['tests/integrations/test_demo_cloud_runtime.py',
                      'tests/integrations/test_alpaca_cloud_runtime.py'],
    'runtime-dr': ['tests/integrations/test_disaster_recovery.py',
                   'tests/integrations/test_alpaca_disaster_recovery.py',
                   'tests/integrations/test_binance_disaster_recovery.py'],
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--uv', type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    results = []
    for profile, targets in TARGETS.items():
        environment = output / profile
        venv.EnvBuilder(with_pip=True).create(environment)
        binary = environment / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        commands = [install_command(ROOT, profile, binary, 'uv', args.uv.resolve()),
                    [str(binary), '-m', 'pip', 'check'],
                    [str(binary), '-m', 'pytest', *targets, '-q', '-ra',
                     f'--junitxml={output / (profile + ".xml")}',
                     '-o', f'cache_dir={output / (profile + "-cache")}']]
        codes = []
        with (output / (profile + '.log')).open('w', encoding='utf-8') as log:
            for command in commands:
                code = subprocess.call(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
                codes.append(code)
                if code:
                    break
        results.append(dict(profile=profile, targets=targets, exit_codes=codes,
                            status='PASS' if not any(codes) else 'FAIL'))
    (output / 'runtime-validation.json').write_text(json.dumps(results, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(results), flush=True)
    return int(any(result['status'] != 'PASS' for result in results))


if __name__ == '__main__':
    raise SystemExit(main())
