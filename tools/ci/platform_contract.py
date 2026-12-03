"""Exact platform applicability shared by collection and independent aggregation."""
from pathlib import Path
import platform


POSIX_NODES = frozenset({
    'tests/integrations/test_release_runtime_references.py::test_preparation_pins_prevent_deletion_until_explicit_abandonment',
    'tests/integrations/test_runtime_preparation.py::test_generation_rejects_restored_mtime_and_replaced_files',
    'tests/integrations/test_runtime_preparation.py::test_generation_includes_symlink_target_and_namespace',
    'tests/integrations/test_runtime_preparation.py::test_bytecode_caches_are_included_in_publication_and_generation',
    'tests/integrations/test_runtime_references.py::test_reference_publication_excludes_retention_contender',
    'tests/integrations/test_runtime_references.py::test_abandonment_excludes_active_operations_and_invalidates_saved_proof',
    'tests/integrations/test_demo_signed_mailbox.py::test_mailbox_creates_private_database_with_public_umask',
    'tests/integrations/test_demo_signed_mailbox.py::test_reopening_mailbox_preserves_existing_sqlite_locks',
})


WINDOWS_NODES = frozenset({
    'tests/integrations/test_binance_demo_runtime.py::test_current_user_credential_available_in_independent_process',
})


def platform_scope(targets, nodes=POSIX_NODES | WINDOWS_NODES):
    return {node for node in nodes
            if any(node == target or node.startswith(target + '::') or
                   node.startswith(target + '[') for target in targets)}


def platform_exclusions(targets):
    nodes = POSIX_NODES if platform.system() == 'Windows' else WINDOWS_NODES
    return platform_scope(targets, nodes)


def current_platform_scope(nodes):
    trusted = Path(__file__).resolve().parents[2]
    files = {node.split('::')[0] for node in nodes}
    files.update(node.split('::')[0] for node in POSIX_NODES
                 if (trusted / node.split('::')[0]).is_file())
    return platform_scope(files, POSIX_NODES)
