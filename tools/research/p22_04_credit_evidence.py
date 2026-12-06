"""Offline credit-cohort audit of explicitly supplied, previously acquired evidence."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


US_STATES = set('AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC'.split())


def read_csv(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def audit(root):
    """Count accession-linked stages, never infer issuer labels from absent records."""
    root = Path(root)
    candidates = read_csv(root / 'r02-e05-daily-candidates-20261205.csv')
    quarterly = read_csv(root / 'r02-e05-quarterly-candidates-20261205.csv')
    headers = json.loads((root / 'r02-e05-header-audit-20261205.json').read_text(encoding='utf-8'))
    covers = read_csv(root / 'r02-e05-cover-audit-20261205.csv')
    financials = read_csv(root / 'r02-real-sample-20261205.csv')
    def accession(row):
        name = Path(row['submission_path']).stem
        return row['cik'], name
    candidate_keys = {accession(row) for row in candidates}
    quarter_keys = {accession(row) for row in quarterly}
    if candidate_keys != quarter_keys:
        raise ValueError('daily/quarterly candidate evidence differs')
    header_keys = {(r['cik'], r['filing']) for r in headers}
    if candidate_keys != header_keys:
        raise ValueError('original-header evidence does not match candidates')
    supplemental = {(r['cik'], r['accession']): r for r in covers}
    issuer_stages = {}
    for row in headers:
        key = row['cik'], row['filing']
        if row['header_ciks'] != [row['cik']] or len(row['sic_codes']) != 1:
            raise ValueError('ambiguous original issuer/SIC evidence')
        financial_sic = 6000 <= int(row['sic_codes'][0]) <= 6799
        incorporation = row['incorporation_codes']
        head_pass = not financial_sic and len(incorporation) == 1 and incorporation[0] in US_STATES
        cover = supplemental.get(key)
        cover_pass = bool(cover and not financial_sic and cover['incorporation_normalized'] in US_STATES)
        previous = issuer_stages.get(row['cik'], dict(header_pass=False, supplemented_pass=False, accessions=[]))
        previous['header_pass'] |= head_pass
        previous['supplemented_pass'] |= head_pass or cover_pass
        previous['accessions'].append(row['filing'])
        issuer_stages[row['cik']] = previous
    # This explicit checkpoint is sourced from the follow-up record, not extrapolated to the remaining pilot.
    checkpoint = (root / 'r02-e05-followup-evidence-20261206.md').read_text(encoding='utf-8')
    if '9/20' not in checkpoint or '6 项正向封面' not in checkpoint:
        raise ValueError('pilot checkpoint changed; update the audit against new evidence')
    china = (root / 'data-admission-20261207' / 'data-report.md').read_text(encoding='utf-8')
    if '10 只历史 SCP' not in china or '5 只实际兑付、5 只未知' not in china:
        raise ValueError('Chinese SCP checkpoint changed; review before relabeling')
    rows = []
    for issuer, stage in sorted(issuer_stages.items()):
        rows.append(dict(issuer_id=issuer, observation_at='2021-10-01T04:00:00Z',
                         provisional_header_pass=stage['header_pass'],
                         provisional_supplemented_pass=stage['supplemented_pass'],
                         source_accessions=';'.join(stage['accessions']),
                         eligibility_source=None, followup_source=None,
                         feature_source=None, features_available_at=None))
    from factorlab.research.credit_risk.cohort import build_cohort
    import pandas as pd
    definition = dict(schema_version=1, method='audit', qualification='DATA_LIMITED',
                      target_event='company_default', horizon_days=365,
                      cohort_id='R02-E05-2021-five-day-candidate-frame', data_version='R02-E05-evidence-20261206',
                      label_definition='company-default-first-event-v1', as_of='2026-12-07T00:00:00Z')
    result = build_cohort(pd.DataFrame(rows), None, definition)
    return dict(schema_version=1, qualification=result['qualification'],
                audit_scope='bounded existing evidence; no new acquisition',
                counts=dict(candidate_accessions=len(candidate_keys), candidate_issuers=len(issuer_stages),
                            header_prescreen_issuers=sum(x['header_pass'] for x in issuer_stages.values()),
                            supplemented_prescreen_issuers=sum(x['supplemented_pass'] for x in issuer_stages.values()),
                            missing_header_incorporation_accessions=sum(not x['incorporation_codes'] for x in headers),
                            cover_supplements=len(covers), fixed_pilot=20, reviewed_pilot_covers=9,
                            positive_pilot_covers=6, explicit_negative_pilot_covers=2,
                            unresolved_reviewed_pilot_covers=1,
                            established_complete_issuer_followup=0, qualified_model_negatives=0),
                china=dict(historical_scp=10, verified_repaid_instruments=5, unknown_instruments=5,
                           qualified_issuer_negatives=0, denominator='bounded historical SCP sample, not issuers'),
                revlon=dict(rows=len(financials), parent_rows=sum(x['cik']=='0000887921' for x in financials),
                            subsidiary_rows=sum(x['cik']=='0000890547' for x in financials),
                            target_event='bankruptcy', event_date='2022-06-15',
                            in_candidate_frame='0000887921' in issuer_stages,
                            usable_for='entity and financial-vintage regression only'),
                missing_fields=['historical anchor eligibility and evidence for each issuer',
                                'complete endpoint-specific follow-up through horizon',
                                'adjudicated company/bond-default events and public times',
                                'qualified original financial feature set and availability',
                                'mature independent training/calibration/test cohorts',
                                'longitudinal rating evidence; independently sourced LGD/EAD'],
                cohort=result, definition=definition, observations=rows,
                public_financial_fixture=financials)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--evidence-root', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    result = audit(args.evidence_root)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / 'data-audit.json').write_text(json.dumps(result, indent=2, default=str)+'\n', encoding='utf-8')
    print(json.dumps({key:result[key] for key in ('qualification','counts','china','revlon')}, indent=2))


if __name__ == '__main__':
    main()
