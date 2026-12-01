"""Compatibility CLI for packaged cross-sectional research stages."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

from factorlab.research.cross_sectional_workflow import main


if __name__ == '__main__':
    main()
