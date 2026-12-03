"""Compatibility entrypoint for the installed capacity collector."""
from factorlab.integrations.runtime_capacity import main, retention_workload, snapshot

__all__ = ['main', 'retention_workload', 'snapshot']


if __name__ == '__main__':
    main()
