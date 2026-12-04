"""Frozen small neural WFO study using existing source and full-account engines."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import importlib.metadata
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
import pandas as pd
import psutil

from p20_01_real_study import eligible_symbols, reconcile
from factorlab.backtest import AShareExecutionBacktester, ExecutionBacktestConfig
from factorlab.backtest.fees import FeeSchedule
from factorlab.data.research_input import ResearchInputAdapter, SAFETY
from factorlab.dataset.identity import file_hash, frame_hash
from factorlab.factors.standard import compute
from factorlab.models.factory import FeatureRef, ModelSpec
from factorlab.models.neural import MLPResearchModel, GRUResearchModel
from factorlab.validation import ExpandingWalkForwardSplitter, WalkForwardRunner


def run(args):
    protocol_path = ROOT / 'configs/research/p20_02_neural.json'
    protocol = json.loads(protocol_path.read_text())
    if not args.resume and not args.verify_only:
        args.output.mkdir(parents=True, exist_ok=False)
    adapter = ResearchInputAdapter(args.candidate, args.source, file_hash(args.candidate / 'manifest.json'))
    symbols = eligible_symbols(adapter, '2015-01-05', '2018-12-28')
    bars = adapter.bars.loc[adapter.bars.symbol.isin(symbols)].copy()
    bars['date'] = pd.to_datetime(bars.date)
    bars = bars.sort_values(['symbol', 'date']).reset_index(drop=True)
    panel = bars.rename(columns={f'raw_{name}': name for name in ('open', 'high', 'low', 'close')})
    names = protocol['features']
    features = compute(panel, names, preset=protocol['feature_library'])
    dataset = pd.concat([bars[['date', 'symbol']], features], axis=1)
    grouped = bars.groupby('symbol', sort=False)
    dataset['entry_date'] = grouped.date.shift(-1)
    dataset['exit_date'] = grouped.date.shift(-6)
    dataset['RAW_RET5'] = grouped.raw_open.shift(-6) / grouped.raw_open.shift(-1) - 1
    dataset = dataset.replace([np.inf, -np.inf], np.nan).sort_values(['date', 'symbol']).reset_index(drop=True)
    calendar = pd.DatetimeIndex(sorted(bars.date.unique()))
    # Endpoint eligibility is distinct from the original feature/history source.
    selected = dataset.loc[dataset.date.ge('2016-01-01') & dataset.exit_date.notna()].copy()
    research_calendar = calendar[(calendar >= '2016-01-01') & (calendar <= selected.date.max())]
    references = tuple(FeatureRef(name, 'Alpha158.' + name, 'qlib-v0.9.7',
                                 file_hash(protocol_path)) for name in names)
    if args.verify_only:
        verify_saved(args.output, dataset, calendar, names, protocol)
        return
    configuration = ExecutionBacktestConfig(top_k=3, minimum_cross_section=5,
        benchmark_open_price_column='raw_open', benchmark_close_price_column='raw_close')
    fees = FeeSchedule.a_share_default()
    jobs = json.loads((args.output / 'jobs.json').read_text()) if args.resume else []
    device_models = [('mlp', seed, args.device) for seed in protocol['seeds']]
    device_models += [('gru', seed, args.device) for seed in protocol['seeds']]
    device_models += [('ridge', 7, 'cpu'), ('lightgbm', 7, 'cpu')]
    for model_id, seed, device in device_models:
        label = f'{model_id}-seed{seed}-{device.replace(":", "-")}'
        destination = args.output / label
        if any(job['job'] == label for job in jobs):
            continue
        destination.mkdir(exist_ok=args.resume)
        parameters = dict(protocol.get(model_id, {}))
        neural = model_id in {'mlp', 'gru'}
        if neural:
            parameters.update({key: value for key, value in protocol['training'].items() if key != 'early_stopping_rounds'})
            parameters['device'] = device
        version = 'neural-v1' if neural else 'training-v1'
        spec = ModelSpec(model_id, version, parameters, references, seed, args.threads, 'research_v2')
        runner = WalkForwardRunner(ExpandingWalkForwardSplitter(**protocol['splitter']),
            model_name=model_id, feature_names=names, target_col='RAW_RET5',
            top_k=3, minimum_cross_section=5, model_directory=destination / 'models',
            model_specs=(spec,), early_stopping_rounds=5 if neural else None)
        process = psutil.Process()
        clock, cpu = time.perf_counter(), time.process_time()
        if device.startswith('cuda'):
            import torch
            torch.cuda.reset_peak_memory_stats()
        walk = runner.run(selected, calendar=research_calendar,
                          history_source=dataset, history_calendar=calendar)
        training_seconds, cpu_seconds = time.perf_counter() - clock, time.process_time() - cpu
        if len(walk.fold_summary) < protocol['minimum_folds']:
            raise RuntimeError('Study requires at least three WFO folds')
        from factorlab.models.base import ResearchModel
        from factorlab.models.factory import DEFAULT_CATALOG
        from factorlab.dataset.sampling import HistorySampler
        reload_checks = []
        for artifact in walk.model_paths:
            model_class = {'mlp': MLPResearchModel, 'gru': GRUResearchModel}.get(model_id, ResearchModel)
            restored = model_class.load(artifact)
            probe = selected.iloc[-31:]
            if model_id == 'gru':
                requirement = DEFAULT_CATALOG.resolve(model_id, version).requirements(spec)
                values = HistorySampler(dataset, calendar=calendar, requirement=requirement).sample(
                    pd.MultiIndex.from_frame(probe[['date', 'symbol']]), role='inference')
            else:
                values = probe[names]
            clock = time.perf_counter()
            scores = restored.predict(values)
            prediction_seconds = time.perf_counter() - clock
            if neural:
                np.testing.assert_allclose(scores, restored.predict(values, batch_size=7), rtol=1e-5, atol=1e-7)
            reload_checks.append(dict(artifact=artifact.name, inference_rows=len(scores),
                inference_seconds=prediction_seconds, artifact_identity=file_hash(artifact),
                best_iteration=getattr(restored, 'best_iteration_', None)))
        first, last = walk.predictions.date.min(), walk.predictions.date.max()
        execution_dates = calendar[(calendar >= first) & (calendar <= calendar[calendar.get_loc(last) + 1])]
        execution_bars = bars.loc[bars.date.isin(execution_dates)]
        benchmark = execution_bars.loc[execution_bars.symbol.eq(symbols[0]), ['date', 'raw_open', 'raw_close']]
        account = AShareExecutionBacktester(configuration, fee_schedule=fees).run(walk.predictions, execution_bars, benchmark)
        errors = reconcile(account, configuration.initial_cash)
        for name, frame in dict(predictions=walk.predictions, folds=walk.fold_summary,
            fit_audit=walk.diagnostic_audit, nav=account.nav, trades=account.trades,
            positions=account.positions, rejections=account.rejections, signals=account.signals).items():
            frame.to_parquet(destination / f'{name}.parquet', index=False)
        jobs.append(dict(job=label, model=model_id, seed=seed, device=device,
            folds=len(walk.fold_summary), predictions=len(walk.predictions),
            training_and_wfo_seconds=training_seconds, process_cpu_seconds=cpu_seconds,
            peak_working_set_bytes=process.memory_info().peak_wset,
            gpu_peak_allocated_bytes=torch.cuda.max_memory_allocated() if device.startswith('cuda') else None,
            artifact_bytes=sum(path.stat().st_size for path in walk.model_paths),
            reload_checks=reload_checks,
            nav_rows=len(account.nav), trades=len(account.trades),
            final_nav=float(account.nav.strategy_nav.iloc[-1]), reconciliation=errors))
        (args.output / 'jobs.json').write_text(json.dumps(jobs, indent=2))
    result = dict(protocol=protocol, protocol_hash=file_hash(protocol_path),
        dataset_hash=frame_hash(dataset), source_manifest=adapter.manifest, safety=SAFETY,
        symbols=symbols, qualification='RAW exploratory; historical reuse; no PIT/financial superiority admission',
        environment={name: importlib.metadata.version(name) for name in ['torch', 'numpy', 'pandas', 'scikit-learn', 'lightgbm', 'xgboost']},
        execution_config=asdict(configuration), jobs=jobs)
    (args.output / 'study.json').write_text(json.dumps(result, indent=2, default=str))
    print(json.dumps(jobs, indent=2))


def verify_saved(output, dataset, calendar, names, protocol):
    """Inference-only replay against the original frozen Test scores."""
    import zipfile
    from factorlab.dataset.sampling import HistorySampler
    from factorlab.models.factory import DEFAULT_CATALOG

    checks = []
    indexed = dataset.set_index(['date', 'symbol'])
    for job in json.loads((output / 'jobs.json').read_text()):
        if job['model'] not in {'mlp', 'gru'}:
            continue
        destination = output / job['job']
        predictions = pd.read_parquet(destination / 'predictions.parquet')
        for fold, frame in predictions.groupby('fold', sort=True):
            artifact = destination / 'models' / f'fold_{fold:03d}_{job["model"]}.pkl'
            cls = MLPResearchModel if job['model'] == 'mlp' else GRUResearchModel
            restored = cls.load(artifact)
            keys = pd.MultiIndex.from_frame(frame[['date', 'symbol']])
            if job['model'] == 'gru':
                spec = ModelSpec('gru', 'neural-v1', protocol['gru'],
                    tuple(FeatureRef.legacy(name) for name in names), job['seed'], 1, 'research_v2')
                requirement = DEFAULT_CATALOG.resolve('gru', 'neural-v1').requirements(spec)
                values = HistorySampler(dataset, calendar=calendar, requirement=requirement).sample(keys, role='inference')
            else:
                values = indexed.loc[keys, names]
            clock = time.perf_counter()
            scores = restored.predict(values)
            seconds = time.perf_counter() - clock
            np.testing.assert_allclose(scores.to_numpy(), frame.score.to_numpy(),
                rtol=1e-5, atol=2e-6 if job['device'].startswith('cuda') else 1e-7)
            np.testing.assert_allclose(scores, restored.predict(values, batch_size=7), rtol=1e-5, atol=1e-7)
            manifest = json.loads(zipfile.ZipFile(artifact).read('manifest.json'))
            losses = manifest['evals_result']['validation']
            assert manifest['best_epoch'] == int(np.argmin(losses)) + 1
            checks.append(dict(job=job['job'], fold=int(fold), rows=len(frame),
                inference_seconds=seconds, max_score_error=float(np.max(np.abs(scores.to_numpy() - frame.score.to_numpy()))),
                artifact_identity=file_hash(artifact), best_epoch=manifest['best_epoch'],
                executed_epochs=len(losses), validation_mse=min(losses),
                training_result=manifest.get('training_result')))
    (output / 'reload_verification.json').write_text(json.dumps(checks, indent=2))
    print(json.dumps([{key: value for key, value in row.items() if key != 'training_result'} for row in checks], indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--verify-only', action='store_true')
    parser.add_argument('--device', default='cpu')
    parser.add_argument('--threads', type=int, default=1)
    run(parser.parse_args())
