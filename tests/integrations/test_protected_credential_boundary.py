"""Both venue readers retain descriptor-based credential protection."""
import json
import os
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='POSIX descriptor credential contract')


def test_alpaca_credential_reader_isolated_and_rejects_unsafe_files(tmp_path):
    from factorlab.integrations.alpaca.cloud_runtime import credential_config

    secret = tmp_path / 'alpaca.json'
    secret.write_text(json.dumps(dict(APCA_API_KEY_ID='offline-key', APCA_API_SECRET_KEY='offline-secret')))
    secret.chmod(0o600)
    assert credential_config(secret).key_id == 'offline-key'
    secret.chmod(0o644)
    with pytest.raises(ValueError):
        credential_config(secret)
    secret.chmod(0o600)
    linked = tmp_path / 'linked.json'
    linked.symlink_to(secret)
    with pytest.raises(OSError):
        credential_config(linked)
    hard = tmp_path / 'hard.json'
    os.link(secret, hard)
    with pytest.raises(ValueError):
        credential_config(secret)
