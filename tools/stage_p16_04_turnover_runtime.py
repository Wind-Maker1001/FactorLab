"""Stage the turnover repair over v4 without importing unrelated runtime changes."""
import argparse
import ast
from pathlib import Path
import shutil


MODULES = (
    'strategies/funding_carry_runtime.py',
    'strategies/package_recovery.py',
    'integrations/binance_futures_trading/demo_instance_host.py',
    'integrations/binance_futures_trading/demo_history_warmup.py',
)


def stage_async(previous, source, destination):
    previous, source, destination = map(Path, (previous, source, destination))
    shutil.copytree(previous, destination, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for name in ('integrations/binance_futures_trading/demo_instance_host.py',
                 'integrations/binance_futures_trading/demo_market_collection.py'):
        (destination / 'factorlab' / name).write_bytes(
            (source / 'factorlab' / name).read_text(encoding='utf-8').encode())


def stage_nullable(previous, source, destination):
    previous, source, destination = map(Path, (previous, source, destination))
    shutil.copytree(previous, destination, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for name in MODULES:
        (destination / 'factorlab' / name).write_bytes(
            (source / 'factorlab' / name).read_text(encoding='utf-8').encode())
    protocol = destination / 'factorlab/strategies/protocol.py'
    validation = """    nullable = data.get('historical_nullable_bar_fields', [])
    if (not isinstance(nullable, list) or any(field not in fields for field in nullable)
            or len(nullable) != len(set(nullable))
            or nullable and not data.get('warmup_bars', 0)):
        raise ValueError('invalid historical nullable bar fields')
"""
    protocol.write_bytes(protocol.read_text(encoding='utf-8').replace(
        "    references = data.get('references', {})\n",
        validation + "    references = data.get('references', {})\n").encode())
    for name, owner_name, method_name in (
            ('strategies/deployment.py', 'DeploymentStore', 'recover_compatible_package'),):
        target = destination / 'factorlab' / name
        baseline = target.read_text(encoding='utf-8')
        implementation = (source / 'factorlab' / name).read_text(encoding='utf-8')
        def method(text):
            nodes = ast.parse(text).body
            if owner_name:
                nodes = next(node for node in nodes if isinstance(node, ast.ClassDef)
                             and node.name == owner_name).body
            return next(node for node in nodes if isinstance(node, ast.FunctionDef)
                        and node.name == method_name)
        old, new = method(baseline), method(implementation)
        lines = baseline.splitlines(keepends=True)
        lines[old.lineno-1:old.end_lineno] = implementation.splitlines(keepends=True)[
            new.lineno-1:new.end_lineno]
        target.write_bytes(''.join(lines).encode())


def stage(previous, source, destination):
    previous, source, destination = map(Path, (previous, source, destination))
    shutil.copytree(previous, destination, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for name in MODULES:
        (destination / 'factorlab' / name).write_bytes(
            (source / 'factorlab' / name).read_text(encoding='utf-8').encode())
    protocol = 'factorlab/strategies/protocol.py'
    text = (previous / protocol).read_text(encoding='utf-8')
    validation = """    fields = data.get('required_bar_fields', [])
    if (not isinstance(fields, list) or any(field != 'quote_volume' for field in fields)
            or len(fields) != len(set(fields))
            or fields and 'closed_bar' not in data['data_types']):
        raise ValueError('invalid required bar fields')
"""
    text = text.replace('def _validate_inputs(data, symbols):\n',
                        'def _validate_inputs(data, symbols):\n' + validation)
    (destination / protocol).write_bytes(text.encode())
    name = 'factorlab/strategies/deployment.py'
    baseline = (previous / name).read_text(encoding='utf-8')
    implementation = (source / name).read_text(encoding='utf-8')
    owner = next(node for node in ast.parse(implementation).body
                 if isinstance(node, ast.ClassDef) and node.name == 'DeploymentStore')
    repair = next(node for node in owner.body
                  if isinstance(node, ast.FunctionDef) and node.name == 'recover_compatible_package')
    lines = implementation.splitlines(keepends=True)
    method = ''.join(lines[repair.lineno - 1:repair.end_lineno])
    old_owner = next(node for node in ast.parse(baseline).body
                     if isinstance(node, ast.ClassDef) and node.name == 'DeploymentStore')
    if any(isinstance(node, ast.FunctionDef) and node.name == repair.name for node in old_owner.body):
        raise ValueError('v4 baseline without package recovery required')
    activation = next(node for node in old_owner.body
                      if isinstance(node, ast.FunctionDef) and node.name == 'activate')
    old_lines = baseline.splitlines(keepends=True)
    old_lines.insert(activation.lineno - 1, method + '\n\n')
    (destination / name).write_bytes(''.join(old_lines).encode())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--previous', type=Path, required=True)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--destination', type=Path, required=True)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--async-repair', action='store_true')
    modes.add_argument('--historical-nullable', action='store_true')
    args = parser.parse_args()
    operation = stage_nullable if args.historical_nullable else stage_async if args.async_repair else stage
    operation(args.previous, args.source, args.destination)
