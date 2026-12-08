"""Normalize a Functions ZIP for non-owner Linux runtime access."""

import argparse
from copy import copy
from hashlib import sha256
import json
from pathlib import Path
import zipfile


def normalize_linux_permissions(source, destination):
    """Preserve entry contents, granting runtime read/traversal without write."""
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(destination, 'x') as output:
        for entry in original.infolist():
            normalized = copy(entry)
            normalized.create_system = 3
            mode = 0o40755 if entry.is_dir() else 0o100644
            normalized.external_attr = (mode << 16) | (0x10 if entry.is_dir() else 0)
            output.writestr(normalized, original.read(entry.filename))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    normalize_linux_permissions(args.source, args.destination)
    print(json.dumps(dict(package=str(args.destination), bytes=args.destination.stat().st_size,
                          sha256=sha256(args.destination.read_bytes()).hexdigest())))


if __name__ == '__main__':
    main()
