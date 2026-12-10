"""Immutable observation contracts and actual information-time qualification."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

from factorlab.dataset.identity import json_hash
from factorlab.models.receipts import utc

SCHEMA = 'FACTORLAB_PROSPECTIVE_CONTRACT_V1'
IDENTITIES = ('research_id', 'strategy_id', 'model_id', 'artifact_id', 'feature_id',
              'parameter_id', 'preprocessor_id')
RULES = ('missing', 'failure', 'exit', 'termination', 'revision')


def validate_contract(contract):
    """Validate a complete frozen specification without inventing defaults."""
    if contract['schema'] != SCHEMA:
        raise ValueError('Unknown prospective contract schema')
    for name in (*IDENTITIES, 'protocol_id', 'version'):
        if not isinstance(contract[name], str) or not contract[name].strip():
            raise ValueError('Explicit contract identity required: ' + name)
    freeze = utc(contract['frozen_at'])
    activation = utc(contract['activated_at'])
    if activation < freeze:
        raise ValueError('Activation precedes freeze')
    if not activation < utc(contract['observation_end']):
        raise ValueError('Observation end must follow activation')
    if utc(contract['model_valid_until']) < activation:
        raise ValueError('Model expired before activation')
    if utc(contract['prediction_valid_until']) > utc(contract['model_valid_until']):
        raise ValueError('Prediction validity extends model validity')
    for name in ('data_sources', 'universe', 'benchmarks'):
        if not contract[name]:
            raise ValueError('Explicit nonempty contract field required: ' + name)
    if len(set(contract['universe'])) != len(contract['universe']):
        raise ValueError('Duplicate universe member')
    for source in contract['data_sources']:
        if not all(source[key] for key in ('source_id', 'version', 'availability_rule')):
            raise ValueError('Versioned source and availability rule required')
    for name in ('capital', 'execution', 'label_maturity', 'evaluation'):
        if not isinstance(contract[name], dict) or not contract[name]:
            raise ValueError('Explicit contract specification required: ' + name)
    evaluation = contract['evaluation']
    if evaluation['minimum_observations'] < 1 or not evaluation['window'] or not evaluation['endpoints']:
        raise ValueError('Frozen evaluation window, endpoints and minimum required')
    if evaluation['mode'] == 'DESCRIPTIVE_ONLY':
        if evaluation['test_family'] is not None:
            raise ValueError('Descriptive observation cannot introduce a formal test family')
    elif evaluation['mode'] == 'FORMAL':
        if not evaluation['test_family']:
            raise ValueError('Formal observation requires frozen test family')
    else:
        raise ValueError('Unknown evaluation mode')
    if any(not contract['rules'][name] for name in RULES):
        raise ValueError('Explicit missing/failure/exit/termination/revision rules required')
    return contract


def load_contract(path):
    """Load and validate the exact versioned contract payload."""
    return validate_contract(json.loads(Path(path).read_text(encoding='utf-8')))


def save_contract(path, contract):
    """Publish once; identical repetitions are idempotent, changes need a new path."""
    validate_contract(contract)
    payload = json.dumps(contract, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            if load_contract(path) != contract:
                raise ValueError('Frozen observation contract cannot be overwritten')
    finally:
        os.unlink(temporary)
    return json_hash(contract)


def qualify_evidence(contract, evidence):
    """Classify actual clocks separately from historical replay and natural acquisition.

    Receipt authenticity and content bindings are checked by their owning handlers;
    this function evaluates the explicitly supplied information-time evidence.
    """
    validate_contract(contract)
    kind = evidence['kind']
    if kind in ('RETROSPECTIVE', 'FROZEN_HISTORICAL_REPLAY'):
        return dict(classification=kind, independent=False, reasons=['HISTORICAL_EVIDENCE'])
    if kind != 'NATURAL_INCREMENT':
        raise ValueError('Unknown evidence kind')
    reasons = []
    times = {}
    for name in ('source_available_at', 'generated_at', 'published_at', 'decision_at', 'entry_at'):
        value = evidence.get(name)
        if value is None:
            reasons.append('MISSING_' + name.upper())
        else:
            times[name] = utc(value)
    for name in IDENTITIES:
        if evidence.get(name) != contract[name]:
            reasons.append('IDENTITY_MISMATCH_' + name.upper())
    if len(times) == 5:
        source, generated, published, decision, entry = (times[n] for n in
            ('source_available_at', 'generated_at', 'published_at', 'decision_at', 'entry_at'))
        if not source <= generated <= published <= decision < entry:
            reasons.append('INFORMATION_TIME_ORDER_VIOLATION')
        if not utc(contract['activated_at']) <= decision < utc(contract['observation_end']):
            reasons.append('OUTSIDE_OBSERVATION_WINDOW')
        if generated < utc(contract['frozen_at']) or published < utc(contract['activated_at']):
            reasons.append('PREDICTION_PRECEDES_FROZEN_ACTIVATION')
        if entry >= min(utc(contract['model_valid_until']), utc(contract['prediction_valid_until'])):
            reasons.append('OUTSIDE_FROZEN_VALIDITY')
    return dict(classification='INDEPENDENT_PROSPECTIVE' if not reasons else kind,
                independent=not reasons, reasons=reasons)


def load_adjusted_snapshot(source, symbols):
    """Load the original adjusted US panel and its verified raw identities."""
    import numpy as np
    import pandas as pd
    from factorlab.dataset.identity import file_hash
    source = Path(source)
    receipt = json.loads((source / 'source.json').read_text(encoding='utf-8'))
    parts, provenance = [], {}
    for symbol in symbols:
        path = source / 'raw' / (symbol + '.json')
        digest = file_hash(path)
        if digest != receipt['symbols'][symbol]['sha256']:
            raise ValueError('Source differs from preserved receipt: ' + symbol)
        raw = json.loads(path.read_text(encoding='utf-8'))['chart']['result'][0]
        quote = raw['indicators']['quote'][0]
        close = np.asarray(quote['close'], dtype=np.float64)
        adj = np.asarray(raw['indicators']['adjclose'][0]['adjclose'], dtype=np.float64)
        adjustment = adj / close
        dates = pd.to_datetime(raw['timestamp'], unit='s', utc=True).tz_convert('America/New_York').tz_localize(None).normalize()
        frame = pd.DataFrame({'date': dates, 'symbol': symbol})
        for field in ('open', 'high', 'low', 'close'):
            frame[field] = (np.asarray(quote[field], dtype=np.float64) * adjustment).astype('float32')
        frame['volume'] = np.asarray(quote['volume'], dtype=np.float32)
        frame['adj_close'] = frame.close
        frame['adjusted_open'] = np.asarray(quote['open'], dtype=np.float64) * adjustment
        parts.append(frame)
        provenance[symbol] = digest
    bars = pd.concat(parts, ignore_index=True).sort_values(['symbol', 'date']).reset_index(drop=True)
    if not bars.groupby('date').symbol.nunique().eq(len(symbols)).all():
        raise ValueError('Incomplete common US23 calendar')
    return bars, provenance


def cross_sectional_open_labels(bars):
    """Original next-open to second-open, population-standardized labels."""
    import numpy as np
    grouped = bars.groupby('symbol', sort=False)
    keys = bars[['date', 'symbol']].copy()
    keys['exit_date'] = grouped.date.shift(-2)
    keys['economic_label'] = grouped.adjusted_open.shift(-2).astype('float64') / grouped.adjusted_open.shift(-1).astype('float64') - 1
    daily = keys.groupby('date').economic_label
    keys['label'] = (keys.economic_label - daily.transform('mean')) / daily.transform(lambda v: v.std(ddof=0)).replace(0, np.nan)
    return keys


def prepare_acquired_labels(source, contract, *, as_of):
    """Use actual receipts and original label math; never advance the clock."""
    import numpy as np
    import pandas as pd
    from factorlab.dataset.identity import file_hash
    from factorlab.experiments.maintenance import NotReady
    from factorlab.cross_market.calendar import us_calendar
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
    bars, hashes = load_adjusted_snapshot(source, symbols)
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
    labels = cross_sectional_open_labels(bars)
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


def feature_implementation():
    from factorlab.dataset.identity import file_hash
    from factorlab.factors import base, registry, momentum, volatility, trend
    return {module.__name__: file_hash(module.__file__)
            for module in (base, registry, momentum, volatility, trend)}


def validate_input_contract(contract, protocol, source, provenance, *, source_id):
    from factorlab.dataset.identity import file_hash
    if protocol['universe']['symbols'] != contract['universe']:
        raise ValueError('Source universe differs from frozen observation')
    binding = dict(source_id=source_id, version=file_hash(source / 'source.json'))
    if not any(all(entry.get(key) == value for key, value in binding.items())
               for entry in contract['data_sources']):
        raise ValueError('Source receipt differs from frozen observation version')
    if contract['feature_id'] != provenance.feature_id:
        raise ValueError('Feature identity differs from original model')
    if contract['feature_implementation'] != feature_implementation():
        raise ValueError('Feature implementation differs from frozen observation')


def prepare_acquired_features(source, protocol, session, decision_at, *, features, minimum_sessions):
    """Compute declared factors from receipt-bound, post-close adjusted Yahoo bars."""
    import numpy as np
    import pandas as pd
    from factorlab.dataset.identity import file_hash, frame_hash
    from factorlab.factors.registry import compute_factors
    receipt = json.loads((source / 'source.json').read_text(encoding='utf-8'))
    parts, hashes = [], {}
    symbols = protocol['universe']['symbols']
    for symbol in symbols:
        path = source / 'raw' / (symbol + '.json')
        digest = file_hash(path)
        if digest != receipt['symbols'][symbol]['sha256']:
            raise ValueError('Source differs from preserved receipt: ' + symbol)
        raw = json.loads(path.read_text(encoding='utf-8'))['chart']['result'][0]
        quote = raw['indicators']['quote'][0]
        adjustment = np.asarray(raw['indicators']['adjclose'][0]['adjclose'], dtype=np.float64) / np.asarray(quote['close'], dtype=np.float64)
        dates = pd.to_datetime(raw['timestamp'], unit='s', utc=True).tz_convert('America/New_York').tz_localize(None).normalize()
        frame = pd.DataFrame(dict(date=dates, symbol=symbol))
        for field in ('open', 'high', 'low', 'close'):
            frame[field] = (np.asarray(quote[field], dtype=np.float64) * adjustment).astype('float32')
        frame['volume'] = np.asarray(quote['volume'], dtype=np.float32)
        frame['adj_close'] = frame.close
        parts.append(frame.loc[frame.date.le(session)])
        hashes[symbol] = digest
    bars = pd.concat(parts, ignore_index=True).sort_values(['symbol', 'date']).reset_index(drop=True)
    if not bars.groupby('date').symbol.nunique().eq(len(symbols)).all():
        return None, dict(status='PENDING_CONTINUOUS_INPUT', reason='incomplete_US23_common_calendar')
    current = bars.loc[bars.date.eq(session)]
    if set(current.symbol) != set(symbols):
        return None, dict(status='PENDING_CONTINUOUS_INPUT', reason='requested_session_missing_US23_assets',
            missing_assets=sorted(set(symbols) - set(current.symbol)))
    if bars.groupby('symbol').size().min() < minimum_sessions:
        return None, dict(status='PENDING_CONTINUOUS_INPUT', reason='insufficient_observed_sessions')
    from factorlab.cross_market.calendar import us_calendar
    schedule = us_calendar(session, session + pd.Timedelta(days=1)).schedule
    close_bound = utc(schedule.loc[session, 'close'])
    if (decision_at < close_bound or any(
            utc(receipt['symbols'][symbol]['retrieved_at']) < close_bound for symbol in symbols)):
        return None, dict(status='PENDING_SESSION_CLOSE', session=str(session.date()))
    names = list(features)
    computed = compute_factors(bars, names)
    features = computed.loc[computed.date.eq(session), ['date', 'symbol', *names]].sort_values('symbol').reset_index(drop=True)
    if not np.isfinite(features[names].to_numpy()).all():
        return None, dict(status='PENDING_CONTINUOUS_INPUT', reason='nonfinite_current_features')
    return features, dict(source_hashes=hashes, source_receipt_sha256=file_hash(source / 'source.json'),
        source_received_at=decision_at.isoformat(), feature_input_id=frame_hash(features))
