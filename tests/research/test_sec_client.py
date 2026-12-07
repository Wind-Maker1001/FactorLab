"""SEC access-limit responses reuse bounded backoff and raw request receipts."""
from factorlab.data.sec_client import SECPublicClient
from factorlab.integrations.binance.client import Response


def test_temporary_access_limit_retries_without_losing_receipt(tmp_path, monkeypatch):
    monkeypatch.setenv('SEC_USER_AGENT', 'FactorLab Research test@example.invalid')
    delays = []
    client = SECPublicClient(budget_root=tmp_path / 'budget', sleep=delays.append)
    replies = iter([Response(403, {'Retry-After': '3'}, b'access temporarily limited'),
                    Response(200, {}, b'{"cik":40545}')])
    client.transport = lambda url, timeout: next(replies)
    result = client.get('https://data.sec.gov/submissions/CIK0000040545.json', archive=tmp_path / 'receipts')
    assert result['cik'] == 40545
    assert delays == [3]
    assert client.status_counts == {'403': 1, '200': 1}
    assert len(list((tmp_path / 'receipts' / 'requests').glob('*.json'))) == 2


def test_sec_replay_uses_bound_manifest_without_contact_or_http(tmp_path, monkeypatch):
    from argparse import Namespace
    import importlib.util
    import json
    from pathlib import Path
    import pytest
    from factorlab.research.data_versions import DataVersionStore

    script = Path(__file__).resolve().parents[2] / 'tools/research/update_research_data.py'
    monkeypatch.syspath_prepend(str(script.parent))
    spec = importlib.util.spec_from_file_location('sec_updater_replay', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.delenv('SEC_USER_AGENT', raising=False)
    manifest = tmp_path / 'sec-input.json'
    manifest.write_text(json.dumps({'companyfacts': {'locator':
        'https://data.sec.gov/api/xbrl/companyfacts/CIK0000040545.json'}}))
    from factorlab.research import data_update
    monkeypatch.setattr(data_update, 'import_sec', lambda args, store: args.sec_manifest)
    args = Namespace(replay_only=True, revise=False, sec_cik='40545')
    assert module.collect_sec(args, DataVersionStore(tmp_path)) == manifest
    args.sec_cik = '123'
    with pytest.raises(ValueError, match='CIK mismatch'):
        module.collect_sec(args, DataVersionStore(tmp_path))
