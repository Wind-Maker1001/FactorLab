"""Stage a private signal closure using a declarative import recipe."""
import argparse
import json
from pathlib import Path

from factorlab.strategies.signal_import import import_signal_source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('recipe', type=Path)
    args = parser.parse_args()
    recipe = json.loads(args.recipe.read_text(encoding='utf-8'))
    for field in ('private_source', 'destination'):
        recipe[field] = args.recipe.resolve().parent / recipe[field]
    destination = import_signal_source(**recipe)
    print(json.dumps({'destination': str(destination)}))


if __name__ == '__main__':
    main()
