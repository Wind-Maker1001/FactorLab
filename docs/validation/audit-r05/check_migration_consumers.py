"""Find executable references to the original bounded migration set."""
import ast
import json
import importlib.util
from pathlib import Path
import re
import subprocess
import sys

root, output = map(Path, sys.argv[1:])
mapping = json.loads((root / 'docs/validation/audit-r05/migration-map.json').read_text(encoding='utf-8'))
sources = mapping['review_original_move_sources']
paths = subprocess.check_output(['git', '-C', str(root), 'ls-files', '-z']).decode().split('\0')
references = []
for name in paths:
    path = root / name
    if not path.is_file() or path.suffix not in {'.py', '.md', '.json', '.toml', '.yaml', '.yml', '.sh', '.ps1', '.txt', '.service', '.in'}:
        continue
    if name in sources or name.startswith('docs/validation/audit-r05/'):
        continue
    text = path.read_text(encoding='utf-8-sig', errors='replace')
    imports, literals = [], []
    if path.suffix == '.py':
        tree = ast.parse(text, filename=name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend((alias.name, node.lineno) for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                parent = '.'.join(Path(name.removeprefix('src/')).parent.parts)
                imported = importlib.util.resolve_name('.' * node.level + (node.module or ''), parent) if node.level else (node.module or '')
                imports.append((imported, node.lineno))
                imports.extend(((imported + '.' if imported else '') + alias.name, node.lineno) for alias in node.names)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                literals.append((node.value, node.lineno))
    for source in sources:
        source_path = Path(source)
        module = source.removeprefix('src/').removesuffix('.py').replace('/', '.')
        hits = set()
        for imported, line in imports:
            if imported in {module, source_path.stem}:
                hits.add((line, 'import', imported))
        for literal, line in literals:
            if source in literal or module in literal or literal == source_path.name:
                hits.add((line, 'path_or_dynamic_literal', literal[:300]))
        if path.suffix != '.py':
            for line, value in enumerate(text.splitlines(), 1):
                if source in value or module in value:
                    hits.add((line, 'command_or_metadata', value.strip()[:300]))
        for line, kind, value in sorted(hits):
            references.append(dict(source=source, consumer=name, line=line, kind=kind, value=value))
result = dict(original_sources=len(sources), references=references,
              method='Tracked text, AST imports including bare imports after sys.path; string paths cover with_name/importlib/subprocess/relative files/selectors; non-Python commands and metadata require semantic classification.')
output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
for row in references:
    print(json.dumps(row, ensure_ascii=True))
