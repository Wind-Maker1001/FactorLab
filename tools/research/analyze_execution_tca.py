"""Read an existing journal or normalized evidence; write research-only TCA."""
import argparse
from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path

from factorlab.research.execution_tca import Benchmark, Context, Evaluation, Observation, analyze_order, analyze_store, write_report
from factorlab.trading.storage import decode


def context_from_json(raw):
    value = dict(raw)
    for name in ('decision_at', 'submitted_at', 'acknowledged_at', 'first_fill_received_at'):
        if value.get(name) is not None:
            value[name] = datetime.fromisoformat(value[name])
    for name in ('decision', 'arrival'):
        if value.get(name) is not None:
            ref = value[name]
            value[name] = Benchmark(Decimal(ref['price']), datetime.fromisoformat(ref['at']), ref['source'])
    if value.get('evaluation') is not None:
        spec = value['evaluation']
        ref = spec['benchmark']
        value['evaluation'] = Evaluation(datetime.fromisoformat(spec['declared_at']), datetime.fromisoformat(spec['at']),
                                         Benchmark(Decimal(ref['price']), datetime.fromisoformat(ref['at']), ref['source']))
    if 'multiplier' in value:
        value['multiplier'] = Decimal(value['multiplier'])
    return Context(**value)


def normalized_rows(path, *, max_line_bytes, max_events):
    with Path(path).open('rb') as stream:
        while line := stream.readline(max_line_bytes + 1):
            if len(line) > max_line_bytes:
                raise ValueError('normalized order exceeds line byte budget')
            raw = json.loads(line)
            context = context_from_json(raw['context'])
            intent = decode(raw['intent'])
            observations = (Observation(decode(item['event']), item.get('liquidity_role')) for item in raw['observations'])
            yield analyze_order(intent, observations, context, max_events=max_events)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--store', type=Path)
    inputs.add_argument('--normalized', type=Path, help='JSONL: context, storage.encode(intent), observations')
    parser.add_argument('--context', type=Path, help='JSON default context and optional orders keyed by client ID')
    parser.add_argument('--output', required=True, type=Path, help='new output directory; never overwrites evidence')
    parser.add_argument('--max-events-per-order', type=int, default=10000)
    parser.add_argument('--max-line-bytes', type=int, default=8 * 1024 * 1024)
    args = parser.parse_args()
    if args.max_line_bytes <= 0:
        parser.error('positive line byte budget required')
    if args.store:
        if args.context is None:
            parser.error('--store requires --context with acquisition identity and currency')
        if args.context.stat().st_size > args.max_line_bytes:
            parser.error('context file exceeds byte budget')
        spec = json.loads(args.context.read_text(encoding='utf-8'))
        context = context_from_json(spec['default'])
        contexts = {key: context_from_json({**spec['default'], **value}) for key, value in spec.get('orders', {}).items()}
        rows = analyze_store(args.store, context, contexts=contexts, max_events=args.max_events_per_order)
    else:
        rows = normalized_rows(args.normalized, max_line_bytes=args.max_line_bytes, max_events=args.max_events_per_order)
    print(json.dumps(write_report(rows, args.output), sort_keys=True))


if __name__ == '__main__':
    main()
