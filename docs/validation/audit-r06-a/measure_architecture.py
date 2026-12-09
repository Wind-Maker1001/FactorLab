"""Reproduce the audit's explicit-import graphs without importing project code."""
import argparse
import ast
import importlib.util
import json
from pathlib import Path
import subprocess
import tomllib


def components(nodes, edges):
    graph = {node: set() for node in nodes}
    for source, target in edges:
        graph[source].add(target)
    index, low, stack, active, found = {}, {}, [], set(), []

    def visit(node):
        index[node] = low[node] = len(index)
        stack.append(node)
        active.add(node)
        for target in sorted(graph[node]):
            if target not in index:
                visit(target)
                low[node] = min(low[node], low[target])
            elif target in active:
                low[node] = min(low[node], index[target])
        if low[node] == index[node]:
            group = []
            while True:
                member = stack.pop()
                active.remove(member)
                group.append(member)
                if member == node:
                    break
            if len(group) > 1:
                found.append(sorted(group))

    for node in sorted(nodes):
        if node not in index:
            visit(node)
    return sorted(found, key=lambda group: (-len(group), group))


def measure(root):
    files = {}
    for path in sorted((root / 'src/factorlab').rglob('*.py')):
        parts = list(path.relative_to(root / 'src').with_suffix('').parts)
        if parts[-1] == '__init__':
            parts.pop()
        files['.'.join(parts)] = path
    edges, dynamic = [], []

    class Imports(ast.NodeVisitor):
        def __init__(self, module, path):
            self.module, self.path, self.depth = module, path, 0

        def add(self, target, node):
            if target in files:
                edges.append(dict(source=self.module, target=target, line=node.lineno,
                                  path=self.path.relative_to(root).as_posix(),
                                  local=bool(self.depth)))

        def visit_If(self, node):
            guard = node.test
            if (isinstance(guard, ast.Name) and guard.id == 'TYPE_CHECKING'
                    or isinstance(guard, ast.Attribute) and guard.attr == 'TYPE_CHECKING'):
                for child in node.orelse:
                    self.visit(child)
            else:
                self.generic_visit(node)

        def visit_FunctionDef(self, node):
            for decorator in node.decorator_list:
                self.visit(decorator)
            self.depth += 1
            for child in node.body:
                self.visit(child)
            self.depth -= 1

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Import(self, node):
            for alias in node.names:
                self.add(alias.name, node)

        def visit_ImportFrom(self, node):
            name = node.module or ''
            if node.level:
                package = self.module if self.path.name == '__init__.py' else self.module.rpartition('.')[0]
                name = importlib.util.resolve_name('.' * node.level + name, package)
            self.add(name, node)
            for alias in node.names:
                self.add(name + '.' + alias.name, node)

        def visit_Call(self, node):
            name = ast.unparse(node.func)
            if name.split('.')[-1] in {'import_module', '__import__', 'run_module', 'run_path'}:
                dynamic.append(dict(source=self.module, line=node.lineno, call=ast.unparse(node),
                                    local=bool(self.depth)))
            self.generic_visit(node)

    for module, path in files.items():
        Imports(module, path).visit(ast.parse(path.read_text(encoding='utf-8-sig'), filename=str(path)))
    edges = [dict(items) for items in sorted({tuple(row.items()) for row in edges})]
    package = lambda name: '.'.join(name.split('.')[:2])
    graphs = {}
    for local in (False, True):
        selected = {(row['source'], row['target']) for row in edges if local or not row['local']}
        package_edges = {(package(a), package(b)) for a, b in selected if package(a) != package(b)}
        suffix = 'all' if local else 'top'
        graphs['modules_' + suffix] = components(files, selected)
        graphs['packages_' + suffix] = components({package(name) for name in files}, package_edges)
    config = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    deployment = []
    for path in sorted((root / 'deploy').rglob('*')):
        if path.is_file() and path.suffix in {'.service', '.sh', '.py'}:
            for number, line in enumerate(path.read_text(encoding='utf-8-sig').splitlines(), 1):
                if 'ExecStart=' in line or 'python -m factorlab' in line:
                    deployment.append(dict(path=path.relative_to(root).as_posix(), line=number, command=line))
    return dict(schema=1, commit=subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True).strip(),
                working_tree_changes=subprocess.check_output(['git', '-C', str(root), 'status', '--porcelain'], text=True).splitlines(),
                method='Explicit resolved module imports; TYPE_CHECKING excluded; parent initialization not synthesized',
                module_count=len(files), edges=edges, scc=graphs, dynamic=dynamic,
                scripts=config['project'].get('scripts', {}), deployment=deployment)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = measure(args.root.resolve())
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps(dict(commit=result['commit'], modules=result['module_count'], edges=len(result['edges']),
                         scc={key: [len(group) for group in groups] for key, groups in result['scc'].items()})))
