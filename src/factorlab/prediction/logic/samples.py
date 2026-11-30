"""Freeze real candidate groups from a read-only PM-01 public-data archive.

Event grouping and token overlap propose hypotheses only; neither proves semantics.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3


STOP = set('will the a an of in on by be to at before after and or is for happen win'.split())


def tokens(text):
    return set(re.findall(r'[a-z0-9]+', text.lower())) - STOP


def freeze_archive(database, output):
    with sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True) as connection:
        records = [json.loads(row[0]) for row in connection.execute(
            "SELECT payload FROM records WHERE kind IN ('Contract','ResolutionRule','Settlement') ORDER BY key")]
    contracts, rules, settlements = {}, {}, {}
    for record in records:
        key = (record['source']['platform'], record['contract_id'])
        target = {'Contract': contracts, 'ResolutionRule': rules, 'Settlement': settlements}[record['kind']]
        if key not in target or record['source']['received_at'] > target[key]['source']['received_at']:
            target[key] = record
    groups = defaultdict(list)
    for key, contract in contracts.items():
        if contract['event_id'] and key in rules:
            groups[(key[0], contract['event_id'])].append(key)
    candidates, seen = [], set()

    def add(keys, category, basis):
        identity = tuple(sorted(keys))
        if identity in seen or len(identity) < 2:
            return
        seen.add(identity)
        candidates.append(dict(candidate_id=f'candidate-{len(candidates):04d}', category=category,
                               contract_keys=[list(k) for k in keys], discovery_basis=basis,
                               status='UNKNOWN', semantic_status='UNCONFIRMED',
                               reason='Original settlement semantics and exception compatibility require confirmation',
                               history_status='NOT_CHECKED'))

    fed = sorted(groups.get(('polymarket', '51456'), []), key=lambda x: int(x[1]))
    add(fed, 'numeric_partition', 'One public event: 2026 Fed cut count, all archived outcomes')
    # One pair per independent event, not quadratic expansion within large events.
    platform_groups = defaultdict(int)
    for group, keys in sorted(groups.items()):
        if platform_groups[group[0]] >= 60:
            continue
        ordered = sorted(keys)
        if len(ordered) < 2 or group == ('polymarket', '51456'):
            continue
        pair = ordered[:2]
        text = ' '.join(contracts[k]['question'] for k in pair).lower()
        category = 'numeric_threshold' if re.search(r'\babove\b|\bbelow\b|\bbetween\b|\bless than\b|\bmore than\b', text) else 'candidate_outcomes'
        add(pair, category, 'Two adjacent contract IDs in one archived platform event; no exhaustiveness inferred')
        platform_groups[group[0]] += 1
    inverted = defaultdict(set)
    for key, contract in contracts.items():
        if key[0] == 'kalshi' and key in rules:
            for token in tokens(contract['question']):
                inverted[token].add(key)
    cross = []
    for key, contract in contracts.items():
        if key[0] != 'polymarket' or key not in rules:
            continue
        words = tokens(contract['question'])
        matches = set().union(*(inverted.get(w, set()) for w in words)) if words else set()
        for other in matches:
            theirs = tokens(contracts[other]['question'])
            shared = len(words & theirs)
            score = shared / len(words | theirs)
            if shared >= 3 and score >= .6:
                cross.append((score, key, other))
    # Same-topic, different-predicate Fed contracts are a deliberate cross-platform
    # counterexample candidate, not a title-similarity equivalence assertion.
    kalshi_fed = sorted(k for k in contracts if k[0] == 'kalshi' and k[1].startswith('KXFED-') and k in rules)
    if fed and kalshi_fed:
        add([fed[0], kalshi_fed[0]], 'cross_platform_semantic_conflict',
            'Fed annual cut count versus target rate at a meeting: distinct observable and time')
    for poly_id, kalshi_id in (('565064', 'KXPRESPARTY-2028-R'), ('565065', 'KXPRESPARTY-2028-D')):
        pair = [('polymarket', poly_id), ('kalshi', kalshi_id)]
        if all(key in contracts and key in rules for key in pair):
            add(pair, 'cross_platform', '2028 US presidential winning-party candidate; settlement clauses must be compared')
    used = set()
    for score, key, other in sorted(cross, reverse=True):
        if len(used) >= 20:
            break
        if key in used:
            continue
        add([key, other], 'cross_platform', f'Title token Jaccard={score:.6f}; similarity is not proof')
        used.add(key)
    # A changed numeric/date token is a candidate only, never an implication.
    skeletons = defaultdict(list)
    for key, contract in sorted(contracts.items()):
        if key in rules:
            skeleton = re.sub(r'\d+', '#', contract['question'].lower())
            skeleton = re.sub(r'\b(?:january|february|march|april|may|june|july|august|september|october|november|december)\b', 'MONTH', skeleton)
            skeletons[(key[0], skeleton)].append(key)
    date_count = 0
    for group, keys in sorted(skeletons.items()):
        if date_count >= 20:
            break
        if len(keys) > 1 and len({contracts[k]['question'] for k in keys}) > 1:
            before = len(candidates)
            add(keys[:2], 'time_or_numeric_variation', 'Same title skeleton after replacing dates/numerals; snapshot/cumulative not inferred')
            date_count += len(candidates) > before
    deadline_count = 0
    for group, keys in sorted(skeletons.items()):
        if deadline_count >= 10:
            break
        dated = sorted((contracts[k]['closes_at'], k) for k in keys if contracts[k]['closes_at'])
        if len(dated) < 2:
            continue
        first = dated[0]
        different = next((item for item in dated[1:] if item[0] != first[0]), None)
        if different:
            before = len(candidates)
            add([first[1], different[1]], 'different_deadlines',
                'Same numeric/date-normalized title, distinct explicit closes_at; expiry is not automatically an event deadline')
            deadline_count += len(candidates) > before
    selected = {tuple(key) for c in candidates for key in c['contract_keys']}
    samples = [dict(contract=contracts[k], rule=rules[k], settlement=settlements.get(k)) for k in sorted(selected)]
    bundle = dict(schema_version=1, captured_at=datetime.now(timezone.utc).isoformat(),
                  selection='Deterministic public-event adjacency, title overlap, and date/numeric skeleton; no outcome filtering',
                  candidates=candidates, samples=samples,
                  summary=dict(real_candidates=len(candidates), strict_real_relations=0,
                               unknown_relations=len(candidates), archived_contracts=len(contracts),
                               selected_contracts=len(samples), categories=dict(Counter(c['category'] for c in candidates)),
                               automatic_matching_accuracy=None, historical_consistency=None))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(bundle, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')
    print(json.dumps(bundle['summary']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    freeze_archive(args.database, args.output)


if __name__ == '__main__':
    main()
