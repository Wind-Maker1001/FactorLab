from dataclasses import replace

import pytest

from factorlab.data.evidence import snapshot_file
from factorlab.data.sec_xbrl import match_key, parse_original_instance


XML = '''<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
 xmlns:us-gaap="http://fasb.org/us-gaap/2023"
 xmlns:dei="http://xbrl.sec.gov/dei/2023"
 xmlns:iso4217="http://www.xbrl.org/2003/iso4217">
 <xbrli:context id="duration"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">123</xbrli:identifier></xbrli:entity>
 <xbrli:period><xbrli:startDate>2023-01-01</xbrli:startDate><xbrli:endDate>2023-12-31</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:context id="instant"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">123</xbrli:identifier></xbrli:entity>
 <xbrli:period><xbrli:instant>2023-12-31</xbrli:instant></xbrli:period></xbrli:context>
 <xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
 <dei:DocumentType contextRef="duration">10-K/A</dei:DocumentType>
 <dei:AmendmentFlag contextRef="duration">true</dei:AmendmentFlag>
 <us-gaap:Revenue contextRef="duration" unitRef="usd" decimals="-6">12345678901234567890.123456789</us-gaap:Revenue>
 <us-gaap:Assets contextRef="instant" unitRef="usd" decimals="INF">-12.50</us-gaap:Assets>
 </xbrli:xbrl>'''


def artifact(tmp_path, text):
    path = tmp_path / 'filing.txt'
    path.write_text(text, encoding='utf-8')
    return snapshot_file(path, 'SEC_ORIGINAL', '2026-12-01T00:00:00Z')


def submission(xml=XML):
    return ('<SEC-HEADER>\n<ACCESSION-NUMBER>0000000123-24-000001\n'
            '<ACCEPTANCE-DATETIME>20240201100000\n</SEC-HEADER>\n'
            '<DOCUMENT>\n<TYPE>EX-101.INS\n<TEXT>\n' + xml + '\n</TEXT>\n</DOCUMENT>')


def test_original_instance_precise_contexts_and_header(tmp_path):
    parsed = parse_original_instance(artifact(tmp_path, submission()))
    assert parsed.supported
    assert parsed.accession == '0000000123-24-000001'
    assert str(parsed.accepted_at) == '2024-02-01 15:00:00+00:00'
    assert parsed.document_type == '10-K/A'
    assert parsed.amendment_flag == 'true'
    assert match_key('123', 'us-gaap', 'Revenue', 'USD', '2023-01-01',
                     '2023-12-31', '12345678901234567890.123456789') in parsed.matches
    assert match_key('123', 'us-gaap', 'Assets', 'USD', None,
                     '2023-12-31', '-12.50') in parsed.matches


def test_unbound_xml_and_inline_are_unverified(tmp_path):
    assert not parse_original_instance(artifact(tmp_path, XML)).supported
    inline = submission('<html xmlns="http://www.w3.org/1999/xhtml"/>').replace(
        'EX-101.INS', '10-K')
    assert not parse_original_instance(artifact(tmp_path, inline)).supported


def test_inline_scale_is_not_instance_semantics(tmp_path):
    scaled = XML.replace('decimals="-6"', 'decimals="-6" scale="6" sign="-"')
    parsed = parse_original_instance(artifact(tmp_path, submission(scaled)))
    assert len(parsed.matches) == 1


def test_accession_listed_separate_xml_preserves_unmodified_submission(tmp_path):
    folded = submission('<XBRL>invalid folded &g\nt;</XBRL>').replace(
        '<TEXT>', '<FILENAME>instance.xml\n<TEXT>').replace(
        '<ACCESSION-NUMBER>', 'ACCESSION NUMBER:')
    original = replace(artifact(tmp_path, folded),
                       locator='https://www.sec.gov/Archives/edgar/data/123/abc/filing.txt')
    path = tmp_path / 'instance.xml'
    path.write_text(XML, encoding='utf-8')
    instance = replace(snapshot_file(path, 'SEC_ORIGINAL_INSTANCE', '2026-12-01T00:00:00Z'),
                       locator='https://www.sec.gov/Archives/edgar/data/123/abc/instance.xml')
    parsed = parse_original_instance(original, instance)
    assert parsed.supported
    assert parsed.provenance['instance_artifact']['sha256'] == instance.sha256
    with pytest.raises(ValueError, match='accession-listed'):
        parse_original_instance(original, replace(instance, locator=instance.locator + '.other'))
