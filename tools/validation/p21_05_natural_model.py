"""Bounded current-session inference with an unchanged standard US23 Ridge."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.dataset.identity import file_hash, frame_hash
from factorlab.dataset.preprocessing import TrainFittedPreprocessor
from factorlab.experiments.maintenance import encode, identity
from factorlab.experiments.maintenance_prospective import ProspectivePublishHandler
from factorlab.factors.registry import compute_factors
from factorlab.models.receipts import PredictionProvenance, PredictionReceipt, receipt_from_scores, utc
from factorlab.models.ridge import RidgeResearchModel
from factorlab.research.model_benchmark.standard import load_protocol


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write(path, value):
    Path(path).write_text(encode(value), encoding='utf-8')


def feature_implementation():
    from factorlab.factors import base, registry, momentum, volatility, trend
    return {module.__name__: file_hash(module.__file__)
            for module in (base, registry, momentum, volatility, trend)}


def validate_input_contract(contract, protocol, source, provenance):
    if protocol['universe']['symbols'] != contract['universe']:
        raise ValueError('Source universe differs from frozen observation')
    binding = dict(source_id='yahoo-US23', version=file_hash(source / 'source.json'))
    if not any(all(entry.get(key) == value for key, value in binding.items())
               for entry in contract['data_sources']):
        raise ValueError('Source receipt differs from frozen observation version')
    if contract['feature_id'] != provenance.feature_id:
        raise ValueError('Feature identity differs from original model')
    if contract['feature_implementation'] != feature_implementation():
        raise ValueError('Feature implementation differs from frozen observation')


def prepare_features(source, protocol, session, decision_at):
    """Use the same adjusted Yahoo bars and four factor definitions as standard_prepare."""
    receipt = read(source / 'source.json')
    parts, hashes = [], {}
    symbols = protocol['universe']['symbols']
    for symbol in symbols:
        path = source / 'raw' / (symbol + '.json')
        digest = file_hash(path)
        if digest != receipt['symbols'][symbol]['sha256']:
            raise ValueError('Source differs from preserved receipt: ' + symbol)
        raw = read(path)['chart']['result'][0]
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
    if bars.groupby('symbol').size().min() < 61:
        return None, dict(status='PENDING_CONTINUOUS_INPUT', reason='MOM60_requires_61_observed_sessions')
    from factorlab.cross_market.calendar import us_calendar
    schedule = us_calendar(session, session + pd.Timedelta(days=1)).schedule
    close_bound = utc(schedule.loc[session, 'close'])
    if (decision_at < close_bound or any(
            utc(receipt['symbols'][symbol]['retrieved_at']) < close_bound for symbol in symbols)):
        return None, dict(status='PENDING_SESSION_CLOSE', session=str(session.date()))
    names = ['MOM20', 'MOM60', 'VOL20', 'PRICE_MA20']
    computed = compute_factors(bars, names)
    features = computed.loc[computed.date.eq(session), ['date', 'symbol', *names]].sort_values('symbol').reset_index(drop=True)
    if not np.isfinite(features[names].to_numpy()).all():
        return None, dict(status='PENDING_CONTINUOUS_INPUT', reason='nonfinite_current_fourfactor_features')
    return features, dict(source_hashes=hashes, source_receipt_sha256=file_hash(source / 'source.json'),
        source_received_at=decision_at.isoformat(), feature_input_id=frame_hash(features))


def run(args):
    output = args.output
    output.mkdir(parents=True, exist_ok=False)
    if args.source is None:
        result = dict(status='PENDING_CONTINUOUS_INPUT', natural_cycle_status='pending',
            required='--source containing source.json and raw/{each original US23 symbol}.json; --session; --source-available-at',
            network_collection=False, model_training=False)
        write(output / 'status.json', result)
        return result
    if not all((args.session, args.source_available_at, args.protocol, args.model_root,
                args.observation_contract, args.decision_at, args.label_entry_at)):
        raise ValueError('--source requires --session, --source-available-at, --protocol and --model-root')
    now = pd.Timestamp(datetime.now(timezone.utc))
    source_available = utc(args.source_available_at)
    if source_available > now:
        raise ValueError('Source availability is in the future')
    session = pd.Timestamp(args.session)
    if session.tzinfo is not None or session != session.normalize():
        raise ValueError('Explicit timezone-naive session date required')
    from factorlab.forward.prospective import load_contract
    contract = load_contract(args.observation_contract)
    decision_at, entry_at = utc(args.decision_at), utc(args.label_entry_at)
    if not (now <= decision_at < entry_at):
        raise ValueError('Decision and label entry must remain genuinely future at inference')
    if utc(contract['decision_at']) != decision_at or utc(contract['label_entry_at']) != entry_at:
        raise ValueError('Decision boundaries differ from frozen observation contract')
    if utc(contract['frozen_at']) > now:
        raise ValueError('Observation contract freeze is in the future')
    if session.date() > now.tz_convert('America/New_York').date():
        result = dict(status='PENDING_CURRENT_SESSION', natural_cycle_status='pending',
            reason='requested_session_is_not_current_New_York_date', session=str(session.date()))
        write(output / 'status.json', result)
        return result
    protocol = load_protocol(args.protocol)
    root = args.model_root
    result = read(root / 'result.json')
    if result['model'] != 'ridge' or result['family'] != 'fourfactor':
        raise ValueError('Original standard fourfactor Ridge required')
    checkpoint = root / 'checkpoint.pkl'
    if file_hash(checkpoint) != result['checkpoint']['sha256']:
        raise ValueError('Original checkpoint identity differs')
    state = read(root / 'preprocessing.json')
    if state != result['preprocessing']:
        raise ValueError('Original preprocessing state differs from training evidence')
    processor = TrainFittedPreprocessor.from_state(state,
        expected_dataset_identity_hash=result['identity']['dataset_identity']['identity_hash'],
        expected_training_key_hash=result['preprocessing']['training_key_hash'])
    model = RidgeResearchModel.load(checkpoint)
    original_path = root / 'test_receipt.json'
    original = PredictionReceipt.load(original_path, expected_id=read(original_path)['receipt_id'])
    if original.provenance.artifact_id != file_hash(checkpoint) or original.provenance.preprocessor_id != processor.state_hash:
        raise ValueError('Original receipt does not bind checkpoint and preprocessing')
    validate_input_contract(contract, protocol, args.source, original.provenance)
    source_receipt = read(args.source / 'source.json')
    unknown = [symbol for symbol in protocol['universe']['symbols']
        if not source_receipt['symbols'].get(symbol, {}).get('retrieved_at')]
    if unknown:
        pending = dict(status='PENDING_SOURCE_CLOCK_EVIDENCE', missing_clock_assets=unknown,
            required='source.json symbols[symbol].retrieved_at with actual UTC retrieval evidence')
        write(output / 'status.json', pending)
        return pending
    for symbol in protocol['universe']['symbols']:
        retrieved = utc(source_receipt['symbols'][symbol]['retrieved_at'])
        if not (retrieved <= source_available <= now):
            raise ValueError('Source as-of precedes actual per-symbol retrieval')
    model_valid_until = utc(contract['model_valid_until'])
    prediction_valid_until = utc(contract['prediction_valid_until'])
    if not (entry_at < prediction_valid_until <= model_valid_until):
        raise ValueError('Frozen validity must cover entry without extending model validity')
    if contract['artifact_id'] != original.provenance.artifact_id or contract['preprocessor_id'] != processor.state_hash:
        raise ValueError('Frozen observation artifact or preprocessing differs')
    features, evidence = prepare_features(args.source, protocol, session, source_available)
    if features is None:
        write(output / 'status.json', dict(evidence, natural_cycle_status='pending'))
        return evidence
    if tuple(processor.features) != ('MOM20', 'MOM60', 'VOL20', 'PRICE_MA20'):
        raise ValueError('Original model feature order differs from standard fourfactor')
    transformed = processor.transform_inference(features, expected_state_hash=contract['preprocessor_id']).astype('float32')
    transformed.index = pd.MultiIndex.from_frame(features[['date', 'symbol']])
    scores = model.predict(transformed)
    features.to_parquet(output / 'features.parquet', index=False)
    generated = datetime.now(timezone.utc).isoformat()
    if utc(generated) >= decision_at:
        raise ValueError('Inference completed after frozen future decision boundary')
    provenance = asdict(original.provenance)
    provenance.update(role='inference', qualification='ACTUAL_ARTIFACT_REUSE_NEW_OBSERVATION_PENDING',
        prediction_data_id=evidence['feature_input_id'], experiment_id='p21-05-natural-standard-ridge',
        window_id=str(session.date()))
    receipt = receipt_from_scores(PredictionProvenance(**provenance), scores.rename('score').reset_index(),
        generated_at=generated, available_at=generated)
    path = output / 'prediction.json'
    receipt.save(path)
    handler = ProspectivePublishHandler(output / 'published')
    work = handler.prepare(dict(now=generated, node=dict(parameters=dict(dependency='prediction')),
        dependencies=dict(prediction=dict(receipt_path=str(path.resolve()), receipt_id=receipt.receipt_id,
            model_valid_until=model_valid_until.isoformat(), prediction_valid_until=prediction_valid_until.isoformat()))))
    operation = identity(dict(inputs=work.inputs, parameters=work.parameters))
    publication = handler.execute(work, output, operation)
    labels = features[['date', 'symbol']].copy()
    labels['label'], labels['label_exit'], labels['available_at'] = np.nan, pd.NaT, pd.NaT
    labels.to_parquet(output / 'pending-labels.parquet', index=False)
    report = dict(status='PUBLISHED_PENDING_LABELS', natural_cycle_status='pending_maturity',
        model_training=False, source_available_at=source_available.isoformat(), generated_at=generated,
        decision_at=decision_at.isoformat(), label_entry_at=entry_at.isoformat(),
        observation_contract_sha256=file_hash(args.observation_contract),
        original_artifact_qualification=original.provenance.qualification, independent_prospective_qualification=False,
        original_checkpoint_sha256=file_hash(checkpoint), preprocessing_id=processor.state_hash,
        feature_evidence=evidence, publication=publication, label_horizon='original two-session adjusted-open cross-sectional standardized label',
        evaluation_status='PENDING_REAL_LABEL_EXIT_AND_AVAILABILITY')
    write(output / 'status.json', report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--source-available-at')
    parser.add_argument('--session')
    parser.add_argument('--model-root', type=Path)
    parser.add_argument('--protocol', type=Path, help='Original standard feature/model protocol')
    parser.add_argument('--observation-contract', type=Path, help='Frozen new observation contract with frozen_at, decision_at, label_entry_at')
    parser.add_argument('--decision-at')
    parser.add_argument('--label-entry-at')
    print(encode(run(parser.parse_args())))


if __name__ == '__main__':
    main()
