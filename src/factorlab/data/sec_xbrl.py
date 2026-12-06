"""Accession-bound original SEC XBRL instance evidence (not inline XBRL)."""
from dataclasses import asdict, dataclass
from decimal import Decimal
import re
import xml.etree.ElementTree as ET

import pandas as pd

XBRLI = 'http://www.xbrl.org/2003/instance'
XBRLDI = 'http://xbrl.org/2006/xbrldi'


@dataclass(frozen=True)
class FilingFacts:
    accession: str | None
    accepted_at: object
    matches: frozenset
    provenance: dict
    document_type: str | None
    amendment_flag: str | None
    supported: bool
    submission_form: str | None = None


def match_key(cik, taxonomy, concept, unit, start, end, value):
    """Numeric equality uses Decimal, not representation-dependent text."""
    return (str(int(cik)).zfill(10), taxonomy, concept, unit, start, end, Decimal(value))


def parse_original_instance(artifact, instance_artifact=None):
    """Parse original SEC submission SGML containing an EX-101.INS document.

    Standalone XML lacks accession/acceptance binding and cannot qualify.
    Dimensioned contexts are excluded: companyfacts has no dimensional identity.
    Inline XBRL and nonnumeric facts are intentionally unsupported.
    """
    raw = artifact.read()
    text = raw.decode('utf-8-sig')
    accession = re.search(r'(?:<ACCESSION-NUMBER>|ACCESSION NUMBER:)\s*([\d-]+)', text)
    acceptance = re.search(r'<ACCEPTANCE-DATETIME>\s*(\d{14})', text)
    accepted = None
    if acceptance:
        accepted = pd.to_datetime(acceptance[1], format='%Y%m%d%H%M%S').tz_localize(
            'America/New_York', ambiguous='raise', nonexistent='raise').tz_convert('UTC')
    header_form = re.search(r'(?:CONFORMED SUBMISSION TYPE:|<CONFORMED-SUBMISSION-TYPE>)\s*([^\s<>]+)', text)
    base = dict(accession=accession[1] if accession else None, accepted_at=accepted,
                provenance=asdict(artifact), submission_form=header_form[1] if header_form else None)
    documents = re.findall(r'<DOCUMENT>(.*?)</DOCUMENT>', text, flags=re.S | re.I)
    instances = [doc for doc in documents if re.search(
        r'<TYPE>\s*EX-101\.INS\s*(?:\r?\n|<)', doc, re.I)]
    if not accession or accepted is None or not instances:
        return FilingFacts(**base, matches=frozenset(), document_type=None,
                           amendment_flag=None, supported=False)
    matches = set()
    doc_type = amendment = None
    for document in instances:
        body = re.search(r'<TEXT>\s*(.*?)\s*</TEXT>', document, re.S | re.I)
        if body is None:
            raise ValueError('SEC instance document lacks TEXT')
        xml = body[1]
        if instance_artifact is not None:
            filename = re.search(r'<FILENAME>\s*([^\r\n<>]+)', document)
            expected = artifact.locator.rsplit('/', 1)[0] + '/' + filename[1].strip()
            if instance_artifact.locator != expected:
                raise ValueError('instance is not the accession-listed source document')
            xml = instance_artifact.read().decode('utf-8-sig').strip()
            base['provenance'] = {**asdict(artifact), 'instance_artifact': asdict(instance_artifact)}
        if xml.startswith('<XBRL>') and xml.endswith('</XBRL>'):
            xml = xml[len('<XBRL>'):-len('</XBRL>')].strip()
        if re.search(r'<!DOCTYPE|<!ENTITY', xml, re.I):
            raise ValueError('DTD/entity declarations are not supported')
        # ElementTree does not retain lexical prefix bindings; use namespace events.
        import io
        namespaces = dict(item for _, item in ET.iterparse(io.StringIO(xml), events=['start-ns']))
        root = ET.fromstring(xml)
        if root.tag != '{' + XBRLI + '}xbrl':
            continue
        contexts = {}
        for context in root.findall('{' + XBRLI + '}context'):
            if context.find('.//{' + XBRLDI + '}explicitMember') is not None or context.find(
                    './/{' + XBRLDI + '}typedMember') is not None:
                continue
            identifier = context.find('.//{' + XBRLI + '}identifier')
            period = context.find('{' + XBRLI + '}period')
            if identifier is None or period is None:
                continue
            if identifier.attrib.get('scheme', '').rstrip('/') != 'http://www.sec.gov/CIK':
                continue
            instant = period.findtext('{' + XBRLI + '}instant')
            end = instant or period.findtext('{' + XBRLI + '}endDate')
            start = None if instant else period.findtext('{' + XBRLI + '}startDate')
            if end:
                contexts[context.attrib['id']] = (identifier.text.strip(), start, end)
        units = {}
        def measure(node):
            lexical = node.text.strip()
            prefix, local = lexical.split(':', 1) if ':' in lexical else ('', lexical)
            uri = namespaces.get(prefix)
            if uri == 'http://www.xbrl.org/2003/iso4217':
                return local
            if uri == XBRLI and local in {'shares', 'pure'}:
                return local
            return None
        for unit in root.findall('{' + XBRLI + '}unit'):
            direct = unit.findall('{' + XBRLI + '}measure')
            if len(direct) == 1:
                units[unit.attrib['id']] = measure(direct[0])
            else:
                numerator = unit.findall('.//{' + XBRLI + '}unitNumerator/{' + XBRLI + '}measure')
                denominator = unit.findall('.//{' + XBRLI + '}unitDenominator/{' + XBRLI + '}measure')
                if len(numerator) == len(denominator) == 1:
                    top, bottom = measure(numerator[0]), measure(denominator[0])
                    if top and bottom:
                        units[unit.attrib['id']] = top + '/' + bottom
        for element in root:
            local = element.tag.rsplit('}', 1)[-1]
            uri = element.tag[1:].split('}', 1)[0]
            is_dei = re.fullmatch(r'https?://(?:xbrl.sec.gov|xbrl.us)/dei/.*', uri) is not None
            if is_dei and local == 'DocumentType':
                doc_type = element.text
            elif is_dei and local == 'AmendmentFlag':
                amendment = element.text
            context = contexts.get(element.attrib.get('contextRef'))
            unit = units.get(element.attrib.get('unitRef'))
            if context is None or unit is None or element.attrib.get(
                    '{http://www.w3.org/2001/XMLSchema-instance}nil') in {'true', '1'}:
                continue
            uri = element.tag[1:].split('}', 1)[0]
            taxonomy = re.fullmatch(r'https?://(?:fasb.org|xbrl.us)/(us-gaap)/.*', uri)
            if taxonomy is None:
                taxonomy = re.fullmatch(r'https?://xbrl.sec.gov/([a-z-]+)/.*', uri)
            if taxonomy is None:
                continue
            # In an XBRL instance decimals expresses accuracy, not a multiplier.
            # scale/sign belong to inline XBRL; accepting them here would misread it.
            if 'scale' in element.attrib or 'sign' in element.attrib:
                continue
            value = Decimal(element.text.strip())
            if not value.is_finite():
                continue
            cik, start, end = context
            matches.add(match_key(cik, taxonomy[1], local, unit, start, end, value))
    return FilingFacts(**base, matches=frozenset(matches), document_type=doc_type,
                       amendment_flag=amendment, supported=bool(matches))
