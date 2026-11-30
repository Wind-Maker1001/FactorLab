"""Create and restore indexed, local historical evidence bundles."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import tempfile
import zipfile


def digest(data):
    return hashlib.sha256(data).hexdigest()


def create(root, selection, destination, index):
    paths = selection.read_text(encoding='utf-8').splitlines()
    destination.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    with zipfile.ZipFile(destination, 'x', compression=zipfile.ZIP_DEFLATED) as bundle:
        for name in paths:
            data = (root / name).read_bytes()
            rows.append({'path': name, 'bytes': len(data), 'sha256': digest(data)})
            bundle.writestr(name, data)
    # One complete recovery pass checks every member against the original bytes.
    with tempfile.TemporaryDirectory(prefix='factorlab-history-') as temporary:
        restore(destination, rows, Path(temporary))
    index.parent.mkdir(parents=True, exist_ok=True)
    with index.open('x', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=['path', 'bytes', 'sha256'])
        writer.writeheader()
        writer.writerows(rows)
    return rows


def restore(bundle, rows, destination):
    destination = destination.resolve()
    with zipfile.ZipFile(bundle) as archive:
        for row in rows:
            target = (destination / row['path']).resolve()
            if not target.is_relative_to(destination):
                raise ValueError(f"Unsafe archive path: {row['path']}")
            data = archive.read(row['path'])
            if len(data) != int(row['bytes']) or digest(data) != row['sha256']:
                raise ValueError(f"Archive integrity failure: {row['path']}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as stream:
                stream.write(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    create_parser = commands.add_parser('create')
    create_parser.add_argument('--root', type=Path, default=Path('.'))
    create_parser.add_argument('--selection', type=Path, required=True)
    create_parser.add_argument('--bundle', type=Path, required=True)
    create_parser.add_argument('--index', type=Path, required=True)
    restore_parser = commands.add_parser('restore')
    restore_parser.add_argument('--bundle', type=Path, required=True)
    restore_parser.add_argument('--index', type=Path, required=True)
    restore_parser.add_argument('--destination', type=Path, required=True)
    restore_parser.add_argument('--path', action='append', help='Restore only these indexed paths')
    args = parser.parse_args()
    if args.command == 'create':
        rows = create(args.root, args.selection, args.bundle, args.index)
        print(json.dumps({'files': len(rows), 'bytes': sum(row['bytes'] for row in rows),
                          'bundle_bytes': args.bundle.stat().st_size, 'recovery': 'PASS'}))
    else:
        with args.index.open(encoding='utf-8', newline='') as stream:
            rows = list(csv.DictReader(stream))
        if args.path:
            selected = set(args.path)
            rows = [row for row in rows if row['path'] in selected]
            if {row['path'] for row in rows} != selected:
                raise ValueError('Requested path is not indexed')
        restore(args.bundle, rows, args.destination)
        print(f'Restored {len(rows)} files')


if __name__ == '__main__':
    main()
