"""Deploy a fixed Paper release; optional DPAPI secret delivery uses SSH stdin."""
import argparse
import json
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
from uuid import uuid4


def deploy(args):
    repo = Path(args.repo).resolve()
    revision = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', args.commit + '^{commit}'], text=True).strip()
    if not re.fullmatch('[0-9a-f]{40}', revision):
        raise ValueError('full commit required')
    ssh = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15', '-i', args.key,
           f'{args.user}@{args.host}']
    remote = f'/tmp/factorlab-alpaca-{revision}-{uuid4().hex}'
    subprocess.run(ssh + [f'umask 077; mkdir {remote}'], check=True)
    try:
        with tempfile.TemporaryDirectory(prefix='factorlab-alpaca-') as directory:
            bundle = Path(directory) / 'release.tar'
            subprocess.run(['git', '-C', str(repo), 'archive', '-o', str(bundle), revision], check=True)
            subprocess.run(['scp', '-q', '-i', args.key, str(bundle),
                            f'{args.user}@{args.host}:{remote}/'], check=True)
        python_arg = getattr(args, 'python', None) or 'auto'
        migration = 'p11-review-fixes' if getattr(args, 'p11_review_fixes', False) else 'default'
        subprocess.run(ssh + [f'tar -xf {remote}/release.tar -C {remote} tools/install_alpaca_paper_runtime.sh && '
                              f'sudo sh {remote}/tools/install_alpaca_paper_runtime.sh {remote}/release.tar '
                              f'{revision} {shlex.quote(python_arg)} {migration}'], check=True)
    finally:
        subprocess.run(ssh + [f'rm -rf -- {shlex.quote(remote)}'], check=False)
    if args.credential_file:
        from factorlab.integrations.alpaca.market_data.client import Credentials
        credentials = Credentials.from_dpapi(args.credential_file)
        payload = json.dumps({'APCA_API_KEY_ID': credentials.key,
                              'APCA_API_SECRET_KEY': credentials.secret,
                              'APCA_API_BASE_URL': 'https://paper-api.alpaca.markets'}).encode()
        # No values in argv, environment, stdout, local plaintext files, or logs.
        command = ('sudo sh -c \'set -eu; umask 077; '
                   'test ! -e /etc/factorlab-alpaca-paper/paper-secret.json; '
                   'cat > /etc/factorlab-alpaca-paper/paper-secret.json; '
                   'chmod 600 /etc/factorlab-alpaca-paper/paper-secret.json\'')
        result = subprocess.run(ssh + [command], input=payload, capture_output=True)
        if result.returncode:
            raise RuntimeError('private credential delivery failed')
        subprocess.run(ssh + ['sudo systemctl start factorlab-alpaca-paper.service '
                              'factorlab-alpaca-paper-health.timer'], check=True)
    print(json.dumps({'deployed_revision': revision, 'host': args.host,
                      'credential_delivered': bool(args.credential_file)}))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--repo', required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--host', required=True)
    parser.add_argument('--user', default='azureuser')
    parser.add_argument('--key', required=True)
    parser.add_argument('--credential-file')
    parser.add_argument('--python', default='auto')
    parser.add_argument('--p11-review-fixes', action='store_true')
    deploy(parser.parse_args())


if __name__ == '__main__':
    main()
