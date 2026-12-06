"""Disk-backed exact order distributions and coverage-aware grouped costs."""
from contextlib import closing
from datetime import datetime
from decimal import Decimal as D
import json
from pathlib import Path
import sqlite3
import tempfile


GROUP_FIELDS = ('evidence_class', 'account', 'strategy', 'allocation', 'currency', 'multiplier', 'market',
                'instrument', 'side', 'order_type', 'liquidity')
SUM_FIELDS = ('requested_quantity', 'filled_quantity', 'unfilled_quantity', 'filled_notional',
              'fee', 'maker_fee', 'taker_fee', 'unknown_role_fee', 'price_cost',
              'delay_price_cost', 'execution_price_cost', 'explicit_execution_cost',
              'decision_filled_notional', 'opportunity_cost')


def json_default(value):
    if isinstance(value, D):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(type(value).__name__)


def dumps(value):
    return json.dumps(value, default=json_default, allow_nan=False, sort_keys=True)


def write_report(rows, output):
    """Stream orders.jsonl and groups.jsonl, using bounded SQLite cache and disk sort.

    Exact nearest-rank percentiles use numeric bps, a reporting float only;
    currency totals and weighted bps remain Decimal. Unknown is JSON null.
    """
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    count = groups = 0
    with tempfile.TemporaryDirectory(prefix='factorlab-tca-report-') as directory:
        with closing(sqlite3.connect(str(Path(directory) / 'stats.sqlite'))) as db:
            db.executescript('PRAGMA cache_size=-4096; PRAGMA temp_store=FILE; '
                             'CREATE TABLE results (identity TEXT PRIMARY KEY,g TEXT,payload TEXT,bps REAL); '
                             'CREATE INDEX results_group ON results(g,bps);')
            with (output / 'orders.jsonl').open('w', encoding='utf-8') as stream, \
                    (output / 'fills.jsonl').open('w', encoding='utf-8') as fill_stream:
                for original in rows:
                    row = dict(original)
                    fills = row.pop('fills', ())
                    for fill in fills:
                        linkage = {field: row[field] for field in GROUP_FIELDS}
                        linkage['client_order_id'] = row['client_order_id']
                        fill_stream.write(dumps(dict(linkage, **fill)) + '\n')
                    payload = dumps(row)
                    key = dumps({field: row[field] for field in GROUP_FIELDS})
                    identity = dumps([row['evidence_class'], row['account'], row['client_order_id']])
                    db.execute('INSERT INTO results VALUES(?,?,?,?)', (identity, key, payload, None if row['price_cost_bps'] is None else float(row['price_cost_bps'])))
                    stream.write(payload + '\n')
                    count += 1
            db.commit()
            with (output / 'groups.jsonl').open('w', encoding='utf-8') as stream:
                for key, in db.execute('SELECT DISTINCT g FROM results ORDER BY g'):
                    sums = {name: D(0) for name in SUM_FIELDS}
                    known = {name: 0 for name in SUM_FIELDS}
                    total = partial = partial_known = rejected = canceled = any_filled = observed = status_known = 0
                    latency = {}
                    vwap_notional = vwap_quantity = cost_quantity = D(0)
                    for payload, in db.execute('SELECT payload FROM results WHERE g=?', (key,)):
                        row = json.loads(payload)
                        total += 1
                        observed += row['filled_quantity'] is not None
                        status_known += row['status'] != 'UNKNOWN'
                        partial += row['had_partial'] is True
                        partial_known += row['had_partial'] is not None
                        any_filled += row['filled_quantity'] is not None and D(row['filled_quantity']) > 0
                        rejected += row['status'] == 'REJECTED'
                        canceled += row['status'] == 'CANCELED'
                        if row['filled_notional'] is not None and row['filled_quantity'] is not None:
                            vwap_notional += D(row['filled_notional'])
                            vwap_quantity += D(row['filled_quantity'])
                        if row['price_cost'] is not None and row['filled_quantity'] is not None:
                            cost_quantity += D(row['filled_quantity'])
                        for name in SUM_FIELDS:
                            if row[name] is not None:
                                sums[name] += D(row[name])
                                known[name] += 1
                        for name in ('decision_to_submission_local_ms', 'submission_to_acknowledgment_local_ms',
                                     'acknowledgment_to_first_fill_received_local_ms'):
                            accumulator = latency.setdefault(name, [D(0), 0])
                            if row[name] is not None:
                                accumulator[0] += D(row[name])
                                accumulator[1] += 1
                    n = db.execute('SELECT count(bps) FROM results WHERE g=?', (key,)).fetchone()[0]
                    quantiles = {}
                    for label, probability in (('p50', D('.5')), ('p90', D('.9')), ('p95', D('.95')), ('p99', D('.99'))):
                        rank = max(0, int((D(n) * probability).to_integral_value(rounding='ROUND_CEILING')) - 1)
                        found = db.execute('SELECT bps FROM results WHERE g=? AND bps IS NOT NULL ORDER BY bps LIMIT 1 OFFSET ?',
                                           (key, rank)).fetchone()
                        quantiles[label] = None if found is None else found[0]
                    # Worst ceil(5% * n) observations, explicitly not interpolated CVaR.
                    tail_n = int((D(n) * D('.05')).to_integral_value(rounding='ROUND_CEILING'))
                    tail = db.execute('SELECT avg(bps) FROM (SELECT bps FROM results WHERE g=? '
                                      'AND bps IS NOT NULL ORDER BY bps DESC LIMIT ?)', (key, tail_n)).fetchone()[0]
                    # Weighted cost uses only orders with an identified benchmark.
                    numerator = denominator = D(0)
                    for payload, in db.execute('SELECT payload FROM results WHERE g=? AND bps IS NOT NULL', (key,)):
                        row = json.loads(payload)
                        numerator += D(row['price_cost'])
                        denominator += D(row['decision_filled_notional'])
                    result = dict(group=json.loads(key), orders=total, observed_orders=observed,
                                  known_counts=known, known_sums={k: sums[k] if known[k] else None for k in sums},
                                  status_known_orders=status_known,
                                  any_fill_order_rate=D(any_filled) / observed if observed else None,
                                  partial_history_known_orders=partial_known,
                                  partial_order_rate=D(partial) / partial_known if partial_known else None,
                                  rejection_rate=D(rejected) / status_known if status_known else None,
                                  cancellation_rate=D(canceled) / status_known if status_known else None,
                                  quantity_fill_rate=(sums['filled_quantity'] / sums['requested_quantity']
                                                      if known['filled_quantity'] == total else None),
                                  price_cost_bps_known_orders=n, price_cost_bps_quantiles=quantiles,
                                  worst_5pct_bps_mean=tail, worst_5pct_orders=tail_n,
                                  weighted_price_cost_bps=numerator / denominator * 10000 if denominator else None,
                                  known_notional_vwap=vwap_notional / vwap_quantity / D(json.loads(key)['multiplier']) if vwap_quantity else None,
                                  known_price_cost_per_base_unit=sums['price_cost'] / cost_quantity if cost_quantity else None,
                                  local_latency_ms={k: dict(known_orders=v[1], mean=v[0] / v[1] if v[1] else None)
                                                    for k, v in latency.items()})
                    stream.write(dumps(result) + '\n')
                    groups += 1
    summary = dict(schema_version=1, orders=count, groups=groups, unknown_encoding='null',
                   quantile_method='nearest_rank', tail_method='worst_ceil_5pct_orders',
                   nav_modified=False, original_records_modified=False)
    (output / 'summary.json').write_text(dumps(summary) + '\n', encoding='utf-8')
    return summary
