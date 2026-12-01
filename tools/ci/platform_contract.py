"""Exact platform applicability shared by collection and independent aggregation."""
from pathlib import Path
import platform


POSIX_NODES = frozenset({
    'tests/integrations/test_demo_signed_mailbox.py::test_mailbox_creates_private_database_with_public_umask',
    'tests/integrations/test_demo_signed_mailbox.py::test_reopening_mailbox_preserves_existing_sqlite_locks',
})


def platform_scope(targets):
    return {node for node in POSIX_NODES
            if any(node == target or node.startswith(target + '::') or
                   node.startswith(target + '[') for target in targets)}


def platform_exclusions(targets):
    return platform_scope(targets) if platform.system() == 'Windows' else set()


def current_platform_scope(nodes):
    trusted = Path(__file__).resolve().parents[2]
    files = {node.split('::')[0] for node in nodes}
    files.update(node.split('::')[0] for node in POSIX_NODES
                 if (trusted / node.split('::')[0]).is_file())
    return platform_scope(files)
