import json
from decimal import Decimal

import pandas as pd
import pytest

from factorlab.data.evidence import snapshot_file
from factorlab.data.sec import SECCompanyFactsAdapter, decode_companyfacts, decode_value


def artifact(tmp_path, name, raw):
    path = tmp_path / name
    path.write_bytes(raw)
    return snapshot_file(path, 'SEC', '2026-12-01T00:00:00Z')


def payload(items):
    return json.dumps({'cik': 123, 'entityName': 'Issuer', 'facts': {'us-gaap': {
        'Revenue': {'units': {'USD': items}}}}}).encode()


def fact(accession='original', **kwargs):
    return dict(start='2023-01-01', end='2023-12-31', val='123.000',
                accn=accession, filed='2024-02-01', form='10-K', fy=2023, fp='FY',
                frame='CY2023', **kwargs)


def test_precision_and_identity(tmp_path):
    raw = payload([fact(), {**fact('amendment'), 'form': '10-K/A'},
                   {**fact('other-period'), 'start': '2023-10-01'}])
    raw = raw.replace(b'"123.000"', b'123456789012345678901234567890.12345678901234567890', 1)
    source = artifact(tmp_path, 'facts.json', raw)
    frame = decode_companyfacts(raw, provenance=source)
    assert len(frame) == 3
    assert decode_value(frame.iloc[0].value, frame.iloc[0].value_type) == Decimal(
        '123456789012345678901234567890.12345678901234567890')
    assert decode_value(frame.iloc[1].value, frame.iloc[1].value_type) == '123.000'
    assert frame.iloc[1].form == '10-K/A'
    assert frame.iloc[2].period_start == '2023-10-01'
    assert frame.iloc[0].cik == '0000000123'
    assert frame.iloc[0].frame == 'CY2023'


ORIGINAL = '0000000123-24-000001'
AMENDMENT = '0000000123-24-000002'
PRECISE = '123456789012345678901234567890.12345678901234567890'


def original_raw(item, accepted='20240201090000'):
    xml = f'''<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
 xmlns:g="http://fasb.org/us-gaap/2023" xmlns:d="http://xbrl.us/dei/2009-01-31"
 xmlns:i="http://www.xbrl.org/2003/iso4217">
 <xbrli:context id="c"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">123</xbrli:identifier></xbrli:entity>
 <xbrli:period><xbrli:startDate>{item['start']}</xbrli:startDate><xbrli:endDate>{item['end']}</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:unit id="u"><xbrli:measure>i:USD</xbrli:measure></xbrli:unit>
 <d:DocumentType contextRef="c">{item['form'].removesuffix('/A')}</d:DocumentType>
 <d:AmendmentFlag contextRef="c">{'true' if item['form'].endswith('/A') else 'false'}</d:AmendmentFlag>
 <g:Revenue contextRef="c" unitRef="u" decimals="INF">{item['val']}</g:Revenue></xbrli:xbrl>'''
    return (f'CONFORMED SUBMISSION TYPE: {item["form"]}\n'
            f'<ACCESSION-NUMBER>{item["accn"]}\n<ACCEPTANCE-DATETIME>{accepted}\n'
            f'<DOCUMENT>\n<TYPE>EX-101.INS\n<TEXT>{xml}</TEXT>\n</DOCUMENT>').encode()


def numeric_payload(items):
    raw = payload(items)
    for item in items:
        raw = raw.replace(json.dumps(item['val']).encode(), str(item['val']).encode())
    return raw


def setup_adapter(tmp_path, with_acceptance=True):
    items = [{**fact(ORIGINAL), 'val': PRECISE},
             {**fact(AMENDMENT), 'form': '10-K/A', 'val': '124'}, fact('unknown')]
    source = artifact(tmp_path, 'snapshot.json', numeric_payload(items))
    originals = {item['accn']: artifact(tmp_path, item['accn'] + '.txt',
                 original_raw(item, time)) for item, time in
                 zip(items[:2], ['20240201090000', '20240201130000'])} if with_acceptance else {}
    submissions = artifact(tmp_path, 'submissions.json', json.dumps({
        'cik': '123', 'filings': {'recent': {
            'accessionNumber': [ORIGINAL, AMENDMENT],
            'acceptanceDateTime': ['2024-02-01T14:00:00Z', '2024-02-01T18:00:00Z']}}}).encode())
    return SECCompanyFactsAdapter(source, submissions=[submissions] if with_acceptance else [],
                                 accession_evidence=originals)


def test_cutoff_retains_original_and_later_amendment(tmp_path):
    adapter = setup_adapter(tmp_path)
    def query(cutoff):
        return adapter.read('financial_facts', security_id='123',
                            knowledge_as_of=cutoff).data.accession.tolist()
    assert query('2024-02-01T14:00:00Z') == []
    assert query('2024-02-01T15:00:00Z') == [ORIGINAL]
    assert query('2024-02-01T18:00:00Z') == [ORIGINAL]
    assert query('2024-02-01T19:00:00Z') == [ORIGINAL, AMENDMENT]
    assert adapter.frame.iloc[0].value == PRECISE
    result = adapter.read('financial_facts')
    assert 'RETROSPECTIVE' in result.metadata.evidence_status
    assert len(result.data) == 3
    assert result.data.iloc[0].raw_provenance['acquired_at'] == '2026-12-01T00:00:00Z'


def test_missing_acceptance_never_uses_filed_or_acquisition(tmp_path):
    adapter = setup_adapter(tmp_path, False)
    assert adapter.read('financial_facts', knowledge_as_of='2030-01-01T00:00:00Z').data.empty
    with pytest.raises(ValueError, match='timezone-aware'):
        adapter.read('financial_facts', knowledge_as_of='2030-01-01')


def test_acceptance_without_original_raw_is_unverified(tmp_path):
    adapter = setup_adapter(tmp_path)
    submissions = snapshot_file(tmp_path / 'submissions.json', 'SEC', '2026-12-01T00:00:00Z')
    snapshot_only = SECCompanyFactsAdapter(adapter.artifact, submissions=[submissions])
    assert snapshot_only.frame.accepted_at.notna().sum() == 2
    assert snapshot_only.read('financial_facts', knowledge_as_of='2030-01-01T00:00:00Z').data.empty


def test_original_raw_value_must_match_snapshot(tmp_path):
    item = fact(ORIGINAL)
    source = artifact(tmp_path, 'snapshot.json', numeric_payload([item]))
    different = artifact(tmp_path, 'original.txt', original_raw({**item, 'val': '999'}))
    frame = decode_companyfacts(source.read(), provenance=source,
                                accession_evidence={ORIGINAL: different})
    assert not frame.iloc[0].historical_evidence
    with pytest.raises(ValueError, match='current snapshot'):
        decode_companyfacts(source.read(), provenance=source,
                            accession_evidence={'original': source})


def test_fake_extracted_json_is_not_original_evidence(tmp_path):
    source = artifact(tmp_path, 'snapshot.json', numeric_payload([fact(ORIGINAL)]))
    fake = artifact(tmp_path, 'fake.json', payload([fact(ORIGINAL)]))
    with pytest.raises(ValueError, match='another accession'):
        decode_companyfacts(source.read(), provenance=source,
                            accession_evidence={ORIGINAL: fake})


def test_acceptance_conflicts_are_rejected(tmp_path):
    item = fact(ORIGINAL)
    source = artifact(tmp_path, 'snapshot.json', numeric_payload([item]))
    original = artifact(tmp_path, 'original.txt', original_raw(item))
    conflicting = artifact(tmp_path, 'conflict.json', json.dumps({
        'accessionNumber': [ORIGINAL],
        'acceptanceDateTime': ['2024-02-01T14:01:00Z']}).encode())
    with pytest.raises(ValueError, match='conflicting SEC acceptance'):
        decode_companyfacts(source.read(), provenance=source, submissions=[conflicting],
                            accession_evidence={ORIGINAL: original})


def test_original_filing_header_timezone(tmp_path):
    raw = payload([fact()]).replace(b'original', b'0000000123-24-000001')
    source = artifact(tmp_path, 'numeric.json', raw)
    header = artifact(tmp_path, 'numeric.txt',
                      b'<ACCESSION-NUMBER>0000000123-24-000001\n<ACCEPTANCE-DATETIME>20240201100000')
    frame = decode_companyfacts(raw, provenance=source, submissions=[header])
    assert frame.iloc[0].accepted_at == pd.Timestamp('2024-02-01T15:00:00Z')
    assert not frame.iloc[0].historical_evidence
