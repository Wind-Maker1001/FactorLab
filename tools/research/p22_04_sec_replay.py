"""Replay a bounded existing SEC financial partition without network acquisition."""
import argparse
import json
from pathlib import Path

from factorlab.data.sec import select_facts
from factorlab.research.data_versions import DataVersionStore, read_partition


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--store', type=Path, required=True)
    parser.add_argument('--version', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    manifest = DataVersionStore(args.store).manifest(args.version)
    key = '0000040545/financial_facts/2009-09'
    if key not in manifest['partitions']:
        # Dataset symbols use the explicitly declared CIK prefix, never a ticker guess.
        keys = [k for k in manifest['partitions'] if k.endswith('/financial_facts/2009-09')]
        if len(keys) != 1:
            raise ValueError('one explicitly identifiable September 2009 partition required')
        key = keys[0]
    frame = read_partition(args.store, manifest['partitions'][key])
    original = frame.loc[frame.accession == '0000040545-09-000071']
    amendment = frame.loc[frame.accession == '0000040545-09-000074']
    verified = frame.loc[frame.historical_evidence.eq(True)]
    import pandas as pd
    times = sorted(pd.to_datetime(verified.accepted_at, utc=True).dropna().unique())
    cutoffs = []
    for time in times:
        for cutoff in (pd.Timestamp(time), pd.Timestamp(time)+pd.Timedelta(microseconds=1)):
            selected = select_facts(frame, security_id='0000040545', knowledge_as_of=cutoff)
            cutoffs.append(dict(cutoff=cutoff.isoformat(), rows=len(selected),
                                accessions=sorted(selected.accession.unique().tolist())))
    result = dict(schema_version=1, version=args.version, partition=key, rows=len(frame),
                  original_rows=len(original), amendment_rows=len(amendment),
                  original_filing_verified_rows=len(verified), cutoffs=cutoffs,
                  interpretation='original and amended accessions retained; acceptance cutoff is not earliest-public certification',
                  credit_qualification='DATA_LIMITED', issuer_followup='not established by financial facts')
    args.output.write_text(json.dumps(result, indent=2)+'\n', encoding='utf-8')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
