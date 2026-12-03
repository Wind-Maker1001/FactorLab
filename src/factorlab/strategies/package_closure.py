"""Static executable source closure over an already verified package snapshot."""


def package_compute_files(manifest, sources):
    """Return reachable Python member names, or None when loading is unprovable.

    ``sources`` is the verified text mapping from ``load_package_sources`` (or
    ``LoadedStrategy.sources``). This function is self-contained so its source
    can also run in an older runtime's migration probe without installing it.
    External imports remain in the returned sources for the probe to resolve.
    """
    import ast
    from importlib.util import resolve_name

    entry = manifest['entrypoint'].split(':')[0].replace('.', '/') + '.py'
    entry_parent = entry.rpartition('/')[0]
    modules = {}
    for name in sources:
        if not name.endswith('.py'):
            continue
        module = name[:-3].replace('/', '.')
        if module == '__init__':
            module = ''
        elif module.endswith('.__init__'):
            module = module[:-9]
        if module in modules:
            # A module/package collision changes Python's resolution priority.
            return None
        modules[module] = name
    # The worker executes the entry file under this synthetic name, with its
    # directory as __path__ only when the manifest opts into package loading.
    synthetic = 'factorlab_selected_strategy'
    modules[synthetic] = entry
    if manifest.get('package', False):
        prefix = entry_parent + '/' if entry_parent else ''
        for name in sources:
            if not name.startswith(prefix) or not name.endswith('.py') or name == entry:
                continue
            suffix = name[len(prefix):-3].replace('/', '.')
            if suffix == '__init__':
                suffix = ''
            elif suffix.endswith('.__init__'):
                suffix = suffix[:-9]
            if suffix:
                modules[synthetic + '.' + suffix] = name

    pending = [(synthetic, entry)]
    visited = set()
    files = set()
    reflective = {'importlib', 'builtins', 'inspect', 'runpy', 'types', 'pkgutil'}
    dynamic = {'__builtins__', '__import__', '__loader__', '__spec__',
               '__package__', '__path__', 'eval', 'exec', 'compile',
               'getattr', 'setattr', 'delattr', 'globals', 'locals', 'vars'}

    def enqueue(target):
        parts = target.split('.')
        for index in range(1, len(parts) + 1):
            parent = '.'.join(parts[:index])
            if parent in modules:
                pending.append((parent, modules[parent]))

    while pending:
        module, name = pending.pop()
        if module in visited:
            continue
        visited.add(module)
        if name not in sources:
            return None
        files.add(name)
        # Include inventory parent initializers conservatively, even where the
        # worker's synthetic entry name bypasses their ordinary import names.
        parents = name.split('/')[:-1]
        for index in range(len(parents) + 1):
            parent = '/'.join(parents[:index])
            initializer = (parent + '/' if parent else '') + '__init__.py'
            if initializer in sources and initializer != name:
                parent_module = parent.replace('/', '.')
                pending.append((parent_module, initializer))
        try:
            tree = ast.parse(sources[name], filename=name)
        except (SyntaxError, ValueError):
            return None
        base = module if (name.endswith('/__init__.py') or name == '__init__.py'
                          or module == synthetic and manifest.get('package', False)) else module.rpartition('.')[0]
        if name == '__init__.py' and manifest.get('package', False) and not entry_parent:
            base = synthetic
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id in dynamic:
                return None
            if isinstance(node, ast.Attribute) and node.attr in {
                    '__dict__', '__globals__', '__builtins__', '__subclasses__',
                    '__getattribute__', '__loader__', '__spec__', '__path__',
                    'modules', 'path', 'meta_path', 'path_hooks',
                    '_getframe', 'currentframe', 'f_builtins', 'f_globals', 'f_locals',
                    'import_module', 'exec_module', 'load_module', 'spec_from_file_location'}:
                return None
            targets = []
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if any(alias.name == '*' for alias in node.names):
                    return None
                if not node.level and node.module == 'sys' and any(
                        alias.name in {'modules', 'path', 'meta_path', 'path_hooks', '*'}
                        for alias in node.names):
                    return None
                try:
                    target = resolve_name('.' * node.level + (node.module or ''), base) if node.level else node.module
                except (ImportError, ValueError):
                    return None
                targets = [target] + [target + '.' + alias.name for alias in node.names]
                if node.level and target not in modules:
                    # Namespace packages need not have their own initializer.
                    if not any(key.startswith(target + '.') for key in modules):
                        return None
            for target in targets:
                if target and target.split('.')[0] in reflective:
                    return None
                if target:
                    enqueue(target)
    return files
