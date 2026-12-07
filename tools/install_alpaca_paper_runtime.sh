#!/bin/sh
set -eu
# Usage: sudo sh install_alpaca_paper_runtime.sh BUNDLE FULL_COMMIT [PYTHON|auto] [p11-review-fixes]
bundle=$1
revision=$2
python=${3:-auto}
migration=${4:-default}
case "$migration" in default|p11-review-fixes) ;; *) exit 78;; esac
if [ "$python" = "auto" ] || [ -z "$python" ]; then
    arch=$(uname -m)
    python="/opt/factorlab/python/cpython-3.13-linux-${arch}-gnu/bin/python3"
fi
case "$revision" in *[!0-9a-f]*|'') printf 'full commit required\n' >&2; exit 78;; esac
[ "${#revision}" = 40 ]
base=/opt/factorlab-alpaca
release=$base/releases/$revision
[ ! -e "$release" ]
if ! getent passwd factorlab-alpaca >/dev/null; then
    useradd --system --home /nonexistent --shell /usr/sbin/nologin factorlab-alpaca
fi
install -d -o factorlab-alpaca -g factorlab-alpaca -m 700 /var/lib/factorlab-alpaca-paper
install -d -o root -g root -m 700 /etc/factorlab-alpaca-paper
install -d -o root -g root -m 755 "$base/releases" "$release/source"
tar -xf "$bundle" -C "$release/source" \
    --anchored --exclude=docs --exclude=tests --exclude=examples --exclude=dev --exclude=.github
"$python" -m venv "$release/venv"
"$release/venv/bin/python" -m pip install --only-binary=:all: -r "$release/source/requirements/alpaca-paper-linux-py313.lock.txt"
"$release/venv/bin/python" -m pip install --no-deps "$release/source"
"$release/venv/bin/python" -m pip check
"$release/venv/bin/python" -m pip freeze > "$release/dependencies.txt"
printf '%s\n' "$revision" > "$release/revision"
printf '#!/bin/sh\nexec %s/venv/bin/python -I -m factorlab.integrations.alpaca.cloud_runtime run --revision %s "$@"\n' "$release" "$revision" > "$release/run"
chmod 755 "$release/run"
install -m 644 "$release/source/deploy/systemd/"factorlab-alpaca-paper* /etc/systemd/system/
# Runtime state is never part of a release or rollback.
if [ -L "$base/current" ]; then
    readlink "$base/current" > "$base/previous-release"
    was_active=false
    if systemctl is-active --quiet factorlab-alpaca-paper.service; then was_active=true; fi
    state_root=$(systemctl show factorlab-alpaca-paper.service --property=Environment --value |
        "$base/current/venv/bin/python" -I -c 'import shlex, sys; env = dict(item.split("=", 1) for item in shlex.split(sys.stdin.read())); print(env.get("FACTORLAB_ALPACA_STATE_ROOT", "/var/lib/factorlab-alpaca-paper"))')
    preparation=
    if [ "$migration" = default ]; then
        previous_pid=$(systemctl show factorlab-alpaca-paper.service --property=MainPID --value)
        previous_exec=$(systemctl show factorlab-alpaca-paper.service --property=ExecStart --value)
        previous_source=$(systemctl show factorlab-alpaca-paper.service --property=Environment --value |
            "$base/current/venv/bin/python" -I -B -c 'import os,shlex,sys
from pathlib import Path
pid, execution = sys.argv[1:]
if int(pid):
    argv = Path(f"/proc/{pid}/cmdline").read_bytes().decode().rstrip("\0").split("\0")
    env = dict(item.split("=", 1) for item in Path(f"/proc/{pid}/environ").read_text().split("\0") if "=" in item)
else:
    argv = shlex.split(execution.split("argv[]=", 1)[1].split(" ;", 1)[0])
    env = dict(item.split("=", 1) for item in shlex.split(sys.stdin.read()) if "=" in item)
    if argv[0].endswith("/run"):
        argv = shlex.split(Path(argv[0]).read_text().splitlines()[1])[1:]
sys.path[:0] = env.get("PYTHONPATH", "").split(os.pathsep) if "-I" not in argv and env.get("PYTHONPATH") else []
from factorlab.strategies.loader import SOURCE_ROOT
print(SOURCE_ROOT)' "$previous_pid" "$previous_exec")
        preparation=$(runuser -u factorlab-alpaca -- "$release/venv/bin/python" -I \
            -m factorlab.strategies.runtime_migration --market alpaca --prepare \
            --state-root "$state_root" --previous-python "$base/current/venv/bin/python" \
            --previous-source "$previous_source")
        preparation=$(printf '%s' "$preparation" | "$base/current/venv/bin/python" -I -c \
            'import json,sys; print(json.load(sys.stdin)["preparation"] or "")')
    fi
    systemctl stop factorlab-alpaca-paper.service
    if [ "$migration" = p11-review-fixes ]; then
        set -- runuser -u factorlab-alpaca -- "$release/venv/bin/python" -I \
            "$release/source/tools/migrate_p11_01_runtime.py" --review-fixes \
            --state-root "$state_root" --previous-python "$base/current/venv/bin/python"
    elif [ -n "$preparation" ]; then
        set -- runuser -u factorlab-alpaca -- "$release/venv/bin/python" -I \
            -m factorlab.strategies.runtime_migration --market alpaca \
            --state-root "$state_root" --admit-prepared "$preparation"
    else
        set -- true
    fi
    if ! "$@"; then
        if "$was_active"; then systemctl start factorlab-alpaca-paper.service; fi
        exit 1
    fi
fi
ln -s "$release" "$base/current.next"
mv -Tf "$base/current.next" "$base/current"
instances_override=/etc/systemd/system/factorlab-alpaca-paper.service.d/96-p11-01-instances.conf
if [ "$migration" = p11-review-fixes ] || [ -f "$instances_override" ]; then
    install -d -m 755 "$(dirname "$instances_override")"
    printf '[Service]\nExecStart=\nExecStart=%s/current/run --instances %s/p11-01/instances.json\n' \
        "$base" "${state_root:-/var/lib/factorlab-alpaca-paper}" > "$instances_override"
fi
systemctl daemon-reload
systemctl enable factorlab-alpaca-paper.service factorlab-alpaca-paper-health.timer
if [ -f /etc/factorlab-alpaca-paper/paper-secret.json ]; then
    # TODO: restore the previous release selection if candidate service startup fails,
    # preserving account state and the committed runtime admission.
    systemctl start factorlab-alpaca-paper.service factorlab-alpaca-paper-health.timer
else
    printf 'Installed; waiting for Paper credential injection\n'
fi
