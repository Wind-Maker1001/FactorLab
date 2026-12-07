"""Compatibility entry point for the installed research updater."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from factorlab.research.data_update import (
    ReusingClient, collect, collect_exchange, collect_sec, import_sec, main,
    milliseconds, probe,
)

if __name__ == '__main__':
    main()
