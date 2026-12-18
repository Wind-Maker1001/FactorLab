# Local market editions

Install PyArrow for publication and import. Use a new store, not an input archive or a query output directory. One source per store. Example with a recorded USD-M settlement:

```python
import json
from pathlib import Path
from fl2.updates import page, update
from fl2.partitions import read

batch = page('BTCUSDT', 'funding', 1790812800000, 1790816400000,
             [dict(funding_time=1790812800001, funding_rate='-0.0002',
                   mark_price='100', rate_type='actual')],
             complete=True, received_at=1790816400001)
args = dict(root='store', source='usdm', parent=None, batches=[batch])
Path('update.json').write_text(json.dumps(args))
receipt = update(**args)
snapshot = read('store', 'usdm', receipt['version'], ['BTCUSDT'], ['2026-10'])
```

Equivalent CLI: `fl2 market.update '{"request":"update.json","output":"receipt"}'`. Retry the exact request after a lost receipt. For a new batch set `parent` to the last published digest. Counts refer to field facts including hourly session labels. Use a fresh output directory.

For pinned fact reads, copy `editions/` and `objects/` together. `import_slice` and `history.export` produce a snapshot and a query result respectively, not a store backup.

To migrate the whole store, move the directory intact. To restore USD-M scheduler audits with a pinned copy, also copy `rounds/` and register the destination under the original logical `root_id` and pinned version. `market_round.run_round` retains reports when given that ID. Without retained reports, verified pages still establish receipt, but cannot establish an earlier 404 or distinguish a backfill from a first receipt.

Ranges are half-open UTC milliseconds keyed by opening or settlement time. Hourly pages need aligned `open_time`, inclusive `close_time`, open/high/low/close/volume/quote_volume. Incomplete sorted pages return `next_request` for the rest of the range. Pass decimal strings to preserve source digits. Only report `available_at` and `disclosed_at` with source evidence. Supply increasing integer `revision` for ordered corrections. Same-revision disagreements remain query conflicts; different settlement types at one time are rejected. No online transport is required.

For existing licensed input use `local(root, source, version, asset, '2016-04', received_at)` from `fl2.updates` to produce batches. CSMAR uses local calendar months, qualified symbols and separate raw and adjusted fields. Coverage describes submitted ranges, not continuous exchange activity. Gaps list absent hourly close records, not missing values or inferred funding dates.

Only native booleans are accepted for complete. An incomplete page needs a last key strictly before the final possible key. Resume from the returned receipt page, not the edition manifest. A distinct request can replace current.json without writing a partition or changing the edition. Only the current request fingerprint is replayable. Before publishing a new edition, inherited untouched objects are checked for presence, not rehashed; touched and imported objects are digest-checked.

For a documented continuous hourly schedule pass calendar=dict(source="venue bulletin ID", asset="BTCUSDT", start=first_open, end=exclusive_end, available_at=actual_known_ms, revision=1) to page or include it in the bars_1h batch. Aligned scope intersects the submitted hours. Use positive source revisions, not arrival order; optional disclosed_at further limits visibility. The evidence describes open sessions, not bar availability. Without evidence the inferred schedule has revision zero and unknown availability; it cannot qualify a strict window. Resubmit the same range with evidence to supplement it.
