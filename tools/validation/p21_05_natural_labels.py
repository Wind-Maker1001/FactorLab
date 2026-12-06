"""Publish a real acquired US23 label vintage for the existing maturity queue."""
from datetime import datetime, timezone
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.cross_market.calendar import us_calendar
from factorlab.dataset.identity import file_hash
from factorlab.experiments.maintenance import NotReady, encode, identity
from factorlab.forward.prospective import load_contract
from factorlab.models.receipts import utc
from factorlab.research.model_benchmark.standard_prepare import load_standard_bars, standard_labels


def prepare_labels(source, contract, *, as_of):
    """Use actual receipts and original label math; never advance the clock."""
    source = Path(source)
    now = utc(as_of)
    exit_at = utc(contract['label_maturity']['exit'])
    if now < exit_at:
        raise NotReady('labels_not_mature')
    receipt = json.loads((source / 'source.json').read_text(encoding='utf-8'))
    symbols = contract['universe']
    acquired = [utc(receipt['symbols'][symbol]['retrieved_at']) for symbol in symbols]
    if any(value > now for value in acquired):
        raise ValueError('Label source acquisition is in the future')
    if any(value < exit_at for value in acquired):
        raise NotReady('label_source_predates_exit')
    bars, hashes = load_standard_bars(source, symbols)
    signal = pd.Timestamp(contract['evaluation']['prediction_arguments']['calendar'][0])
    entry = utc(contract['label_maturity']['entry'])
    final_session = exit_at.tz_convert('America/New_York').tz_localize(None).normalize()
    calendar = us_calendar(signal, final_session).schedule
    sessions = pd.DatetimeIndex(calendar.index).tz_localize(None).normalize()
    if len(sessions) != 3 or utc(calendar.iloc[1]['open']) != entry or utc(calendar.iloc[2]['open']) != exit_at:
        raise ValueError('Label boundaries differ from original two-session exchange calendar')
    for symbol in symbols:
        dates = bars.loc[bars.symbol.eq(symbol), 'date']
        if dates.duplicated().any():
            raise ValueError('Label source has duplicate sessions')
        if not sessions.isin(dates).all():
            raise NotReady('label_source_missing_session')
    labels = standard_labels(bars)
    labels = labels.loc[labels.date.eq(signal)].copy()
    if len(labels) != len(symbols) or not labels.exit_date.eq(final_session).all():
        raise ValueError('Label source differs from frozen horizon')
    if not np.isfinite(labels.label).all():
        raise NotReady('labels_missing_numeric_values')
    labels['label_exit'] = exit_at
    labels['available_at'] = max(acquired)
    return labels[['date', 'symbol', 'label', 'label_exit', 'available_at']], dict(
        source_receipt_sha256=file_hash(source / 'source.json'), source_hashes=hashes,
        source_available_at=max(acquired).isoformat(), label_exit=exit_at.isoformat())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--contract', required=True, type=Path)
    parser.add_argument('--maintenance-config', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    contract = load_contract(args.contract)
    labels, evidence = prepare_labels(args.source, contract, as_of=datetime.now(timezone.utc))
    config = json.loads(args.maintenance_config.read_text(encoding='utf-8'))
    args.output.mkdir(parents=True, exist_ok=False)
    path = args.output / 'labels.parquet'
    labels.to_parquet(path, index=False)
    evidence.update(labels_sha256=file_hash(path), contract_sha256=file_hash(args.contract))
    configuration = config['configuration']
    period = contract['evaluation']['prediction_arguments']['calendar'][0]
    matched = [observation for observation in configuration['observation'].values()
               if load_contract(observation['protocol_path']) == contract]
    if len(matched) != 1:
        raise ValueError('Exactly one matching frozen observation is required')
    matched[0]['labels'][period] = dict(path=str(path.resolve()))
    configuration['version'] = identity(dict(previous_version=configuration['version'], label_vintage=evidence))
    (args.output / 'label-vintage.json').write_text(encode(evidence), encoding='utf-8')
    (args.output / 'maintenance.json').write_text(encode(config), encoding='utf-8')
    print(encode(dict(status='MATURE_LABEL_VINTAGE_READY', **evidence)))


if __name__ == '__main__':
    main()
