"""Exercise installed research modules without provider access."""
import argparse
import importlib
import importlib.metadata
import json
from pathlib import Path
import socket
import sys


def check(output):
    def offline(*args, **kwargs):
        raise AssertionError('installation acceptance must not contact providers')
    socket.create_connection = offline
    socket.socket.connect = offline
    package = importlib.import_module('factorlab_research')
    package_root = next(iter(package.__path__))
    assert 'site-packages' in Path(package_root).parts
    modules = []
    for path in sorted(Path(package_root).rglob('*.py')):
        if path.name == '__main__.py':
            continue
        name = 'factorlab_research.' + '.'.join(path.relative_to(package_root).with_suffix('').parts)
        name = name.removesuffix('.__init__')
        module = importlib.import_module(name)
        assert 'site-packages' in Path(module.__file__).parts
        modules.append(name)
    dependency = importlib.import_module('factorlab')
    assert 'site-packages' in Path(dependency.__file__).parts
    evidence = dict(python=sys.version, research_version=importlib.metadata.version('factorlab-research'),
                    dependency_version=importlib.metadata.version('factorlab'), module_count=len(modules),
                    modules=modules, provider_access=False, installed=True)
    output.write_text(json.dumps(evidence, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'module_count':len(modules), 'installed':True, 'provider_access':False}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    check(parser.parse_args().output)
