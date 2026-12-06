#!/bin/sh
set -eu
# Usage: rollback_alpaca_paper_runtime.sh FULL_COMMIT [SEALED_MIGRATION_POLICY QUALIFICATION [EXECSTART_OVERRIDE]]
revision=$1
policy=${2:-}
qualification=${3:-}
override=${4:-}
staged_override=
trap 'if [ -n "$staged_override" ]; then rm -f "$staged_override"; fi' EXIT
case "$revision" in *[!0-9a-f]*|'') exit 78;; esac
[ "${#revision}" = 40 ]
base=/opt/factorlab-alpaca
release=$base/releases/$revision
[ -x "$release/run" ]
if [ -n "$policy" ]; then [ -f "$policy" ]; fi
if [ -n "$qualification" ]; then [ -n "$policy" ]; fi
current=$(readlink -f "$base/current")
previous_python=$current/venv/bin/python
python=$release/venv/bin/python
if [ -n "$override" ]; then
    staged_override=$(mktemp "${override}.rollback.XXXXXX")
    cp -p "$override" "$staged_override"
    "$python" -I -B -c '
from pathlib import Path
import re, sys
path = Path(sys.argv[1])
old, new = (value.encode("ascii") for value in sys.argv[2:])
data = path.read_bytes()
pattern = rb"(?m)^(ExecStart=[^\r\n]*[ \t]--revision[ \t]+)" + re.escape(old) + rb"(?=[ \t\r\n]|$)"
replacement, count = re.subn(pattern, lambda match: match[1] + new, data)
if count != 1:
    raise ValueError("override must name the exact current revision once")
path.write_bytes(replacement)
' "$staged_override" "${current##*/}" "$revision"
fi
state_root=$(systemctl show factorlab-alpaca-paper.service --property=Environment --value |
    "$previous_python" -I -B -c 'import shlex,sys; env=dict(item.split("=",1) for item in shlex.split(sys.stdin.read()) if "=" in item); print(env.get("FACTORLAB_ALPACA_STATE_ROOT", "/var/lib/factorlab-alpaca-paper"))')
previous_source=$(systemctl show factorlab-alpaca-paper.service --property=Environment --value |
    "$previous_python" -I -B -c 'import os,shlex,sys; env=dict(item.split("=",1) for item in shlex.split(sys.stdin.read()) if "=" in item); sys.path[:0]=env.get("PYTHONPATH", "").split(os.pathsep) if env.get("PYTHONPATH") else []; from factorlab.strategies.loader import SOURCE_ROOT; print(SOURCE_ROOT)')
# Run sealed admission policy with the destination interpreter/source, without
# copying policy or any other candidate source into the historical release.
migrate() {
    if [ -z "$policy" ]; then
        runuser -u factorlab-alpaca -- "$python" -I -B \
            -m factorlab.strategies.runtime_migration "$@"
        return
    fi
    runuser -u factorlab-alpaca -- "$python" -I -B -c '
import importlib.util, sys
path = sys.argv.pop(1)
name = "factorlab.strategies.runtime_migration"
spec = importlib.util.spec_from_file_location(name, path)
module = importlib.util.module_from_spec(spec)
sys.modules[name] = module
spec.loader.exec_module(module)
module.main()
' "$policy" "$@"
}
set -- --market alpaca --prepare --state-root "$state_root" \
    --previous-python "$previous_python" --previous-source "$previous_source"
if [ -n "$qualification" ]; then set -- "$@" --qualification "$qualification"; fi
preparation=$(migrate "$@")
preparation=$(printf '%s' "$preparation" | "$python" -I -B -c \
    'import json,sys; print(json.load(sys.stdin)["preparation"])')
was_active=false
if systemctl is-active --quiet factorlab-alpaca-paper.service; then was_active=true; fi
systemctl stop factorlab-alpaca-paper.service
if ! migrate --market alpaca --state-root "$state_root" --admit-prepared "$preparation"; then
    if "$was_active"; then systemctl start factorlab-alpaca-paper.service; fi
    exit 1
fi
if [ -n "$staged_override" ]; then
    mv -f "$staged_override" "$override"
    staged_override=
fi
ln -s "$release" "$base/current.rollback"
mv -Tf "$base/current.rollback" "$base/current"
if [ -n "$override" ]; then systemctl daemon-reload; fi
if ! systemctl start factorlab-alpaca-paper.service; then
    printf 'Rollback admission committed; retain destination release and repair its startup before restarting. Returning to the previous release requires a new qualified admission.\n' >&2
    exit 1
fi
