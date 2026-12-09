"""Measure Python import edges and SCCs at a revision or in a working tree."""
import argparse
import ast
import io
import json
from pathlib import Path
import subprocess
import tarfile


def sources(root, revision):
    if revision:
        archive = subprocess.check_output(['git', '-C', str(root), 'archive', revision, 'src/factorlab'])
        with tarfile.open(fileobj=io.BytesIO(archive)) as stream:
            return {m.name: stream.extractfile(m).read().decode('utf-8-sig')
                    for m in stream.getmembers() if m.isfile() and m.name.endswith('.py')}
    return {p.relative_to(root).as_posix(): p.read_text(encoding='utf-8-sig')
            for p in (root / 'src/factorlab').rglob('*.py')}


def components(nodes, edges):
    adjacency = {n: set() for n in nodes}
    for a, b in edges:
        adjacency[a].add(b)
    index, low, stack, active, found = {}, {}, [], set(), []

    def visit(node):
        index[node] = low[node] = len(index)
        stack.append(node)
        active.add(node)
        for child in sorted(adjacency[node]):
            if child not in index:
                visit(child)
                low[node] = min(low[node], low[child])
            elif child in active:
                low[node] = min(low[node], index[child])
        if low[node] == index[node]:
            group = []
            while True:
                child = stack.pop()
                active.remove(child)
                group.append(child)
                if child == node:
                    break
            if len(group) > 1:
                found.append(sorted(group))
    for node in sorted(nodes):
        if node not in index:
            visit(node)
    return sorted(found, key=lambda g: (-len(g), g))


def measure(files):
    modules = {path: path.removeprefix('src/').removesuffix('.py').replace('/', '.').removesuffix('.__init__')
               for path in files}
    known = set(modules.values())
    imports = []
    for path, source in sorted(files.items()):
        owner = modules[path]
        package = owner if path.endswith('/__init__.py') else owner.rpartition('.')[0]
        tree = ast.parse(source, filename=path)
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            type_only = False
            child, ancestor = node, parents.get(node)
            while ancestor is not None:
                if (isinstance(ancestor, ast.If) and child in ancestor.body
                        and isinstance(ancestor.test, (ast.Name, ast.Attribute))):
                    type_only |= ast.unparse(ancestor.test) in {'TYPE_CHECKING', 'typing.TYPE_CHECKING'}
                child, ancestor = ancestor, parents.get(ancestor)
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            else:
                base = node.module or ''
                if node.level:
                    parts = package.split('.')
                    base = '.'.join(parts[:len(parts) - node.level + 1] + ([base] if base else []))
                targets = [base + '.' + alias.name if base + '.' + alias.name in known else base
                           for alias in node.names]
            for target in targets:
                while target and target not in known:
                    target = target.rpartition('.')[0]
                if target and target != owner:
                    imports.append(dict(source=owner, target=target, line=node.lineno, type_only=type_only))
    edges = sorted({(e['source'], e['target']) for e in imports if not e['type_only']})
    package = lambda name: '.'.join(name.split('.')[:2])
    package_nodes = {package(n) for n in known}
    package_edges = sorted({(package(a), package(b)) for a, b in edges if package(a) != package(b)})
    return dict(module_count=len(known), runtime_edges=edges,
                type_only_edges=sorted({(e['source'], e['target']) for e in imports if e['type_only']}),
                module_scc=components(known, edges), package_edges=package_edges,
                package_scc=components(package_nodes, package_edges))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--revision')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = measure(sources(args.root, args.revision))
    result['revision'] = args.revision or 'working-tree'
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: len(result[key]) for key in ('runtime_edges', 'module_scc', 'package_edges', 'package_scc')}))
