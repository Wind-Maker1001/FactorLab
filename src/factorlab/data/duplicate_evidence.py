from __future__ import annotations
from collections import Counter
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import pandas as pd

def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def classify(records):
    """Compare complete native lexemes, without choosing a preferred candidate."""
    fields = sorted(set().union(*(r.keys() for r in records)))
    changed = [k for k in fields if any((k in r, r.get(k)) != (k in records[0], records[0].get(k)) for r in records[1:])]
    if any(k in changed for k in ('Scode', 'Coname', 'Trddt')):
        return 'IDENTITY_AMBIGUITY', changed
    return ('CONFLICTING_VALUES' if changed else 'EXACT_DUPLICATE'), changed


def summarize(args, *, partition_pattern):
    """Enrich derived evidence without reopening native workbooks."""
    out, private, root = Path(args.output), Path(args.private_output), Path(args.checkpoints)
    stats = Counter()
    changed_fields = Counter()
    with (private / 'candidate-lineage.jsonl').open(encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            candidates = row['candidates']
            numeric = False
            for field in row['differing_fields'].split(';'):
                changed_fields[field] += 1
                values = [r.get(field) for r in candidates]
                if field not in {'Scode', 'Coname', 'Trddt'} and all(v not in {None, '', '-', '--'} for v in values):
                    numeric |= len({Decimal(v) for v in values}) > 1
            stats['keys_with_actual_nonempty_numeric_disagreement'] += numeric
            stats['keys_with_numeric_disagreement_and_identity_ambiguity'] += numeric and row['classification'] == 'IDENTITY_AMBIGUITY'
            stats['keys_with_only_adjustment_field_differences'] += set(row['differing_fields'].split(';')) <= {'Adclsprc', 'Adclsprcp', 'Adret'}
            stats['keys_with_same_supplier_code'] += len({r['Scode'] for r in candidates}) == 1
            locators = row['locators']
            stats['keys_in_adjacent_rows_of_same_sheet_and_member'] += len(locators) == 2 and locators[0]['member'] == locators[1]['member'] and locators[0]['sheet'] == locators[1]['sheet'] and abs(int(locators[0]['row']) - int(locators[1]['row'])) == 1
            stats['keys_with_one_blank_and_one_populated_adjusted_close'] += len(candidates) == 2 and sum(r.get('Adclsprc') not in {None, ''} for r in candidates) == 1
    impact = json.loads((out / 'impact-summary.json').read_text(encoding='utf-8'))
    impact.update(stats)
    impact['keys_with_any_native_difference'] = impact['duplicate_keys']
    impact['differing_field_key_counts'] = dict(changed_fields)
    impact['numeric_definition'] = 'Two nonempty native numeric lexemes have different exact Decimal values; counts include identity-ambiguous keys and exclude blank-versus-populated alone.'
    dump(out / 'impact-summary.json', impact)
    coverage = []
    for path in sorted((root / 'monthly').glob(partition_pattern)):
        receipt = json.loads((root / (path.parent.name + '.json')).read_text(encoding='utf-8'))
        frame = pd.read_parquet(path, columns=['date', 'row'])
        coverage.append(dict(member=receipt['member'], partition_start=frame.date.min(), partition_end=frame.date.max(), partition_rows=len(frame), physical_row_min=int(frame.row.astype(int).min()), physical_row_max=int(frame.row.astype(int).max())))
    manifest = json.loads((out / 'input-manifest.json').read_text(encoding='utf-8'))
    manifest['partition_member_coverage'] = coverage
    manifest['code_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    manifest['native_reader_sha256'] = hashlib.sha256(Path(__file__).with_name('market_evidence.py').read_bytes()).hexdigest()
    manifest['identity_boundary'] = 'Native Scode equality is observed; Coname disagreement is isolated, not proof of different issuers. Stable historical issuer identity remains unverified.'
    dump(out / 'input-manifest.json', manifest)
    print(json.dumps(dict(derived_statistics=dict(stats), member_coverage=coverage), ensure_ascii=False), flush=True)
