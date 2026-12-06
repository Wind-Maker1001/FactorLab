import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


@pytest.mark.parametrize('reject', [False, True])
@pytest.mark.parametrize('use_override', [False, True])
def test_rollback_switches_override_only_after_admission(tmp_path, reject, use_override):
    bash = shutil.which('bash')
    if bash is None:
        pytest.skip('requires POSIX shell')
    old, new = 'a' * 40, 'b' * 40
    base = tmp_path / 'release-base'
    commands = tmp_path / 'commands'
    commands.mkdir()
    log = tmp_path / 'operations'
    override = tmp_path / '99-existing.conf'
    original = (b'# retained\r\n[Service]\r\nExecStart=\r\nExecStart=/current/python run --revision '
                + old.encode() + b' --instances /custom/instances.json  \r\n')
    override.write_bytes(original)
    for revision in (old, new):
        release = base / 'releases' / revision
        (release / 'venv/bin').mkdir(parents=True)
        (release / 'run').write_text('#!/bin/sh\n')
        (release / 'run').chmod(0o755)
        python = release / 'venv/bin/python'
        python.write_text('''#!/bin/sh
case "$*" in
  *"SOURCE_ROOT"*) printf '/installed/source\\n';;
  *"shlex"*) printf '/custom/state\\n';;
  *) exec "$REAL_PYTHON" "$@";;
esac
''')
        python.chmod(0o755)
    # Substitute filesystem operations in the fixture; exercise the real script
    # and real byte-preserving override transformation without system writes.
    script = Path(__file__).parents[2] / 'tools/rollback_alpaca_paper_runtime.sh'
    fixture = tmp_path / 'rollback.sh'
    fixture.write_text(script.read_text().replace('base=/opt/factorlab-alpaca',
                                                 'base=' + str(base).replace('\\', '/')))
    for name, text in {
        'readlink': '#!/bin/sh\nprintf "%s/releases/%s\\n" "$BASE" "$OLD"\n',
        'ln': '#!/bin/sh\nprintf "select\\n" >> "$LOG"\n',
        'mv': '''#!/bin/sh
case "$*" in
 *current.rollback*) printf 'symlink\\n' >> "$LOG";;
 *) /usr/bin/mv "$@";;
esac
''',
        'systemctl': '#!/bin/sh\nprintf "%s\\n" "$*" >> "$LOG"\n',
        'runuser': '''#!/bin/sh
case "$*" in
 *--prepare*) printf '{"preparation":"/private/proof"}\\n';;
 *--admit-prepared*) printf 'admit\\n' >> "$LOG"; exit "$REJECT";;
esac
''',
    }.items():
        path = commands / name
        path.write_text(text)
        path.chmod(0o755)
    env = dict(os.environ, PATH=str(commands) + os.pathsep + os.environ['PATH'],
               BASE=str(base).replace('\\', '/'), OLD=old, LOG=str(log).replace('\\', '/'),
               REAL_PYTHON=sys.executable.replace('\\', '/'), REJECT=str(int(reject)))
    args = [bash, str(fixture), new]
    if use_override:
        args += ['', '', str(override)]
    result = subprocess.run(args, env=env, capture_output=True, text=True)
    assert result.returncode == int(reject), result.stderr
    expected = original.replace(old.encode(), new.encode()) if use_override and not reject else original
    assert override.read_bytes() == expected
    operations = log.read_text()
    assert ('symlink' in operations) is not reject
    assert ('daemon-reload' in operations) == (use_override and not reject)
    if not reject:
        assert operations.index('admit') < operations.index('symlink')
