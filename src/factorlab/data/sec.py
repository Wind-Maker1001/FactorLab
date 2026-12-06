"""Local SEC facts decoding; acquisition time never substitutes for acceptance."""
from __future__ import annotations

from dataclasses import asdict
from decimal import Decimal
import json
import re

import pandas as pd

from factorlab.data.evidence import SourceArtifact
from factorlab.data.hub.contracts import QueryResult, SourceMetadata, UnsupportedQueryError

COLUMNS = ['cik', 'entity_name', 'taxonomy', 'concept', 'unit', 'period_start',
           'period_end', 'value', 'value_type', 'accession', 'filed', 'form', 'fy',
           'fp', 'frame', 'accepted_at', 'acceptance_provenance', 'raw_provenance',
           'accession_provenance', 'historical_evidence']
IDENTITY_KEYS = ('cik', 'taxonomy', 'concept', 'unit', 'period_start', 'period_end',
                 'accession', 'form', 'fy', 'fp', 'frame')
IDENTITY = (*IDENTITY_KEYS, 'value', 'value_type')


def decode_value(value: str, value_type: str):
    """Restore numeric facts without interpreting text facts as numbers."""
    if value_type not in {'decimal', 'string'}:
        raise ValueError('unknown SEC value_type')
    return Decimal(value) if value_type == 'decimal' else value


def _json(raw):
    return json.loads(raw, parse_float=Decimal, parse_int=Decimal,
                      parse_constant=_invalid_constant)


def _invalid_constant(value):
    raise ValueError('nonfinite JSON number: ' + value)


def _time(value):
    result = pd.Timestamp(value)
    if pd.isna(result) or result.tzinfo is None:
        raise ValueError('timezone-aware timestamp required')
    return result.tz_convert('UTC')


def _rows(raw):
    data = _json(raw)
    for taxonomy, concepts in data['facts'].items():
        for concept, definition in concepts.items():
            for unit, items in definition['units'].items():
                for item in items:
                    value = item['val']
                    if not isinstance(value, (Decimal, str)):
                        raise ValueError('fact must be a JSON number or string')
                    yield dict(cik=str(int(data['cik'])).zfill(10),
                               entity_name=data.get('entityName'), taxonomy=taxonomy,
                               concept=concept, unit=unit, value=str(value),
                               value_type='decimal' if isinstance(value, Decimal) else 'string',
                               period_start=item.get('start'), period_end=item['end'],
                               accession=item['accn'], filed=item.get('filed'),
                               form=item.get('form'), fy=str(item['fy']) if 'fy' in item else None,
                               fp=item.get('fp'), frame=item.get('frame'))


def _acceptances(artifacts, cik):
    result = {}
    for artifact in artifacts:
        raw = artifact.read()
        if raw.lstrip().startswith(b'{'):
            data = _json(raw)
            if 'cik' in data and str(int(data['cik'])).zfill(10) != cik:
                raise ValueError('submissions CIK mismatch')
            filings = data.get('filings', {}).get('recent', data)
            accessions, times = filings['accessionNumber'], filings['acceptanceDateTime']
            if len(accessions) != len(times):
                raise ValueError('unaligned submissions arrays')
            entries = zip(accessions, times)
        else:
            text = raw.decode('utf-8')
            accession = re.search(r'(?:<ACCESSION-NUMBER>|ACCESSION NUMBER:)\s*([\d-]+)', text)
            accepted = re.search(r'<ACCEPTANCE-DATETIME>\s*(\d{14})', text)
            if accession is None or accepted is None:
                raise ValueError('original metadata needs accession and acceptance')
            # Original SEC header timestamps are Eastern wall time, not UTC.
            stamp = pd.to_datetime(accepted[1], format='%Y%m%d%H%M%S').tz_localize(
                'America/New_York', ambiguous='raise', nonexistent='raise')
            entries = [(accession[1], stamp)]
        for accession, value in entries:
            if not value:
                continue
            stamp = _time(value)
            if accession in result and result[accession][0] != stamp:
                raise ValueError('conflicting SEC acceptance timestamps')
            result[accession] = stamp, asdict(artifact)
    return result


def decode_companyfacts(raw: bytes, *, provenance: SourceArtifact,
                        submissions=(), accession_evidence=None, instance_evidence=None):
    """Return exact text values, typed for Decimal restoration.

    Accession evidence maps to original SEC submissions containing XBRL instances.
    A snapshot plus a submissions acceptance join is insufficient.
    """
    if raw != provenance.read():
        raise ValueError('raw bytes differ from artifact')
    rows = list(_rows(raw))
    accepted = _acceptances(submissions, str(int(_json(raw)['cik'])).zfill(10))
    from .sec_xbrl import parse_original_instance, match_key
    originals = {}
    for accession, artifact in (accession_evidence or {}).items():
        if artifact.sha256 == provenance.sha256:
            raise ValueError('current snapshot cannot serve as accession evidence')
        original = parse_original_instance(artifact, (instance_evidence or {}).get(accession))
        if original.accession != accession:
            raise ValueError('accession evidence contains another accession')
        originals[accession] = original
    for row in rows:
        stamp, reference = accepted.get(row['accession'], (pd.NaT, None))
        original = originals.get(row['accession'])
        evidenced_form = None
        if original is not None:
            evidenced_form = original.document_type
            if original.amendment_flag in {'true', '1'} and evidenced_form and not evidenced_form.endswith('/A'):
                evidenced_form += '/A'
            if original.submission_form is not None and original.submission_form != evidenced_form:
                evidenced_form = None
        matched = (original is not None and original.supported
                   and evidenced_form == row['form'] and row['value_type'] == 'decimal'
                   and match_key(row['cik'], row['taxonomy'], row['concept'], row['unit'],
                                 row['period_start'], row['period_end'], row['value']) in original.matches)
        if original is not None and original.accepted_at is not None:
            if reference is not None and stamp != original.accepted_at:
                raise ValueError('conflicting SEC acceptance timestamps')
            stamp, reference = original.accepted_at, original.provenance
        row.update(accepted_at=stamp, acceptance_provenance=reference,
                   raw_provenance=asdict(provenance),
                   accession_provenance=original.provenance if matched else None,
                   historical_evidence=bool(matched and reference is not None))
    frame = pd.DataFrame(rows, columns=COLUMNS)
    frame['accepted_at'] = pd.to_datetime(frame.accepted_at, utc=True)
    return frame


def select_facts(frame, *, security_id=None, start=None, end=None, knowledge_as_of=None):
    """Select end-date coverage and strictly prior, evidenced filing acceptances."""
    if security_id is not None:
        frame = frame.loc[frame.cik.eq(str(int(security_id)).zfill(10))]
    if start is not None:
        frame = frame.loc[frame.period_end.ge(str(pd.Timestamp(start).date()))]
    if end is not None:
        frame = frame.loc[frame.period_end.le(str(pd.Timestamp(end).date()))]
    if knowledge_as_of is not None:
        cutoff = _time(knowledge_as_of)
        frame = frame.loc[frame.historical_evidence.eq(True) &
                          pd.to_datetime(frame.accepted_at, utc=True).lt(cutoff)]
    return frame.copy().reset_index(drop=True)


class SECCompanyFactsAdapter:
    capabilities = frozenset({'financial_facts'})

    def __init__(self, companyfacts: SourceArtifact, *, submissions=(), accession_evidence=None, instance_evidence=None):
        self.artifact = companyfacts
        self.frame = decode_companyfacts(companyfacts.read(), provenance=companyfacts,
                                        submissions=submissions, accession_evidence=accession_evidence,
                                        instance_evidence=instance_evidence)

    def read(self, kind, *, symbol=None, security_id=None, start=None, end=None,
             knowledge_as_of=None):
        if kind not in self.capabilities or symbol is not None:
            raise UnsupportedQueryError('SEC requires financial_facts and CIK security_id')
        frame = select_facts(self.frame, security_id=security_id, start=start, end=end,
                             knowledge_as_of=knowledge_as_of)
        return QueryResult(frame, SourceMetadata(
            source_id='SEC_COMPANYFACTS', data_version=self.artifact.sha256,
            identity_keys=IDENTITY_KEYS,
            acquired_at=self.artifact.acquired_at, coverage='OBSERVED_FACTS_NO_FILL',
            time_fields={'accepted_at': 'SEC_FILING_ACCEPTANCE_UTC',
                         'filed': 'FILING_DATE_NOT_KNOWLEDGE_TIME',
                         'acquired_at': 'LOCAL_ACQUISITION_NOT_PUBLICATION'},
            provenance={'companyfacts': asdict(self.artifact),
                        'selection': 'STRICT_ACCEPTANCE_CUTOFF' if knowledge_as_of is not None
                        else 'RETROSPECTIVE_CURRENT_SNAPSHOT'},
            evidence_status=('ACCESSION_EVIDENCE_FILTERED', 'FORMAL_ADMISSION_BLOCKED')
            if knowledge_as_of is not None else
            ('RETROSPECTIVE', 'PIT_UNVERIFIED', 'FORMAL_ADMISSION_BLOCKED')))
