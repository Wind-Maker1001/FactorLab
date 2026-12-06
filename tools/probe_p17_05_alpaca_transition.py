"""Collect exact installed-package transition evidence without admission writes."""
import argparse
import ast
from hashlib import sha256
import json
import inspect
from pathlib import Path
import subprocess
import sys


def source_endpoints(migration, python, requests, source):
    """Collect source identities only; this is never an admission proof."""
    from factorlab.strategies.package_closure import package_compute_files
    from factorlab.trading.storage import decode
    script = 'import sys; sys.path.insert(0, ' + repr(str(source.resolve())) + ')\n'
    script += inspect.getsource(package_compute_files)
    script += '\nimport json\nfrom factorlab.trading.storage import dumps\n'
    script += 'requests = json.loads(sys.argv[1])\nresults = []\n'
    script += 'package_probe = ' + repr(migration._PACKAGE_PROBE) + '\n'
    script += '''
for package, demo in requests:
    sys.argv = ['probe', package, sys.argv[2], 'demo' if demo else 'default']
    exec(package_probe)
    results.append(dict(binding=strategy.binding, manifest=strategy.package_manifest,
                        sources=sources, compute_closure=sorted(visited)))
    strategy.close()
print(dumps(dict(packages=results, qualification='source-closure-only-not-admission')))
'''
    output = subprocess.check_output(
        [str(python), '-I', '-B', '-c', script,
         json.dumps([(str(path), demo) for path, demo in requests]), json.dumps(migration._AUDITED)],
        text=True, timeout=300)
    return decode(json.loads(output))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy-source', required=True, type=Path)
    parser.add_argument('--previous-source', required=True, type=Path)
    parser.add_argument('--candidate-source', required=True, type=Path)
    parser.add_argument('--python', required=True, type=Path)
    parser.add_argument('--package', required=True, type=Path, action='append')
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--source-only', action='store_true', help='Collect endpoints, not environment/admission evidence')
    args = parser.parse_args()
    sys.path.insert(0, str(args.policy_source.resolve()))
    from factorlab.strategies import runtime_migration as migration
    from factorlab.trading.storage import dumps

    # Use the probe's exact canonicalization, including across Python versions.
    tree = ast.parse(migration._PACKAGE_PROBE)
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == 'ast_identity')
    namespace = dict(ast=ast, sha256=sha256, json=json)
    exec(compile(ast.Module(body=[function], type_ignores=[]), '<probe-identity>', 'exec'), namespace)
    module = 'factorlab.integrations.alpaca.cloud_runtime'
    cloud = args.candidate_source / 'factorlab/integrations/alpaca/cloud_runtime.py'
    digest = namespace['ast_identity'](ast.parse(cloud.read_bytes()))
    migration._AUDITED = {key: list(values) for key, values in migration._AUDITED.items()}
    if digest not in migration._AUDITED[module]:
        migration._AUDITED[module].append(digest)
    requests = [(package.resolve(), False) for package in args.package]
    result = dict(audited=migration._AUDITED, candidate_cloud_ast=digest,
                  python=str(args.python), packages=[str(path) for path, _ in requests])
    for name, source in (('previous', args.previous_source), ('replacement', args.candidate_source)):
        if args.source_only:
            batch = source_endpoints(migration, args.python, requests, source)
        else:
            batch = migration.probe_batch(args.python, requests, source_root=source.resolve())
            if not batch['immutable']:
                batch['packages'] = [migration.probe(args.python, package, source_root=source.resolve())
                                     for package, _ in requests]
        result[name] = batch
    endpoints = {}
    for old, new in zip(result['previous']['packages'], result['replacement']['packages'], strict=True):
        manifest = old['manifest']
        if not args.source_only:
            migration.require_compatible(old, dict(new, sources=old['sources']), manifest)
        elif old['manifest'] != new['manifest']:
            raise ValueError('package manifest changed during endpoint collection')
        endpoints[manifest['package_id']] = [
            {key: migration.content_identity(proof[key]) for key in ('sources', 'compute_closure')}
            for proof in (old, new)]
    result['endpoints'] = endpoints
    with args.output.open('x', encoding='utf-8') as stream:
        stream.write(dumps(result) + '\n')


if __name__ == '__main__':
    main()
