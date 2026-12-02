"""Build four independent portfolio variants from an existing private sleeve plan."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from factorlab.strategies.portfolio_package import build_portfolio_packages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sleeve-plan', type=Path, required=True)
    parser.add_argument('--destination', type=Path, required=True)
    parser.add_argument('--configuration-output', type=Path, required=True)
    args = parser.parse_args()
    manifests = build_portfolio_packages(**vars(args))
    print(json.dumps([dict(package_id=m['package_id'], version=m['strategy_version']) for m in manifests], indent=2))


if __name__ == '__main__':
    main()
