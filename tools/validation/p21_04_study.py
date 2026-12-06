"""Reproduce frozen diagnostics from retained P20-R01 evidence without training."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
if sys.argv[1:2] != ['dispatch']:
    sys.path.insert(0, str(ROOT / 'src'))

import numpy as np
import pandas as pd

from factorlab.dataset.identity import file_hash, frame_hash, json_hash
from factorlab.research.cross_sectional_statistics import daily_diagnostics
from factorlab.research.model_drift.distributions import fit_reference, diagnose
from factorlab.research.model_drift.study import portable
from factorlab.research.model_drift.warning import forecast_contrasts, infer_contrasts


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def save(path, value):
    Path(path).write_text(json.dumps(portable(value), ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def resources(start, cpu, destination):
    import psutil
    process = psutil.Process()
    memory = process.memory_info()
    return dict(wall_seconds=time.perf_counter()-start, cpu_seconds=time.process_time()-cpu,
        logical_cpus=os.cpu_count(), peak_working_set_bytes=getattr(memory, 'peak_wset', memory.rss),
        peak_measurement='WINDOWS_PROCESS_PEAK_WORKING_SET' if hasattr(memory, 'peak_wset') else 'CURRENT_RSS',
        output_storage_bytes=sum(p.stat().st_size for p in Path(destination).rglob('*') if p.is_file()))


def compact(report):
    return dict(overall=report['overall'], correlation=dict(status=report['correlation']['status'],
        rms_change=report['correlation']['rms_change'], pairs=len(report['correlation']['pairs'])),
        universe=report['universe'], common_security={k:v for k,v in report['common_security'].items() if k!='features'},
        within_security_summary={symbol: {metric: float(np.mean(values)) if values else None for metric, values in
            {m:[row[m] for row in features.values() if row.get(m) is not None]
             for m in ('psi','normalized_wasserstein')}.items()}
             for symbol, features in report['within_security'].items()})


def historical(args):
    start, cpu = time.perf_counter(), time.process_time()
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    protocol = read(args.protocol)
    save(out/'protocol.json', protocol)
    protocol_id = json_hash(protocol)
    primary_signals, all_daily, summaries, snapshots, identities, contrasts = {}, [], [], [], [], []
    offset = 0
    for family in protocol['families']:
        source = args.panels/family/'panel.parquet'
        panel = pd.read_parquet(source)
        panel['date'] = pd.to_datetime(panel.date)
        panel['exit_date'] = pd.to_datetime(panel.exit_date)
        for year in protocol['years']:
            manifest = read(args.panels/family/str(year)/'manifest.json')
            original = read(args.original_panels/family/str(year)/'manifest.json')
            if manifest['dataset_identity'] != original['dataset_identity']:
                raise ValueError('Reconstruction differs from preserved dataset identity')
            if manifest['panel_sha256'] != file_hash(source):
                raise ValueError('Panel content differs from reconstruction manifest')
            features = manifest['features']
            train_bounds = manifest['partitions']['train']
            train = panel[panel.date.between(train_bounds['start'], train_bounds['end']) & np.isfinite(panel.label)]
            test = panel[panel.date.between(f'{year}-01-01', f'{year}-12-31')]
            dates = pd.DatetimeIndex(sorted(test.date.unique()))
            assets = sorted(test.symbol.unique())
            frame = train.set_index(['date','symbol'])[features]
            reference = fit_reference(frame, feature_id=json_hash(features),
                data_id=manifest['dataset_identity']['identity_hash'], train_start=train_bounds['start'],
                train_end=train_bounds['end'], min_samples=32)
            identities.append(dict(family=family, year=year, reference_id=reference.reference_id,
                dataset_identity=manifest['dataset_identity'], training_rows=len(train),
                train_start=train_bounds['start'], train_end=train_bounds['end'],
                frozen_panel_path=str(source), feature_id=json_hash(features),
                qualification='RECONSTRUCTED_SAME_CONTENT_HISTORICAL_REFERENCE'))
            snapshot = diagnose(reference, test[test.date>=dates[-protocol['observation_days']]].set_index(
                ['date','symbol'])[features], expected_assets=assets, min_samples=32)
            snapshots.append(dict(family=family, year=year, reference_id=reference.reference_id, **compact(snapshot)))
            drift_series = pd.DataFrame(index=dates, columns=protocol['signals'], dtype=float)
            if family == protocol['primary_scope']['family']:
                window = protocol['observation_days']
                for i in range(window-1, len(dates), protocol['historical_drift_cadence_sessions']):
                    current = test[test.date.between(dates[i-window+1], dates[i])].set_index(['date','symbol'])[features]
                    report = diagnose(reference, current, expected_assets=assets, min_samples=32)
                    for name, metric in [('mean_feature_psi','psi'), ('mean_normalized_wasserstein','normalized_wasserstein')]:
                        values = [v[metric] for v in report['overall'].values() if v[metric] is not None]
                        drift_series.loc[dates[i], name] = np.mean(values) if values else np.nan
                drift_series.iloc[:,:2] = drift_series.iloc[:,:2].ffill()
            member_scores = {}
            candidates = []
            for model in protocol['models']:
                for seed in protocol['seeds']:
                    if model=='ridge' and seed!=20261203:
                        continue
                    root = args.suite/f'{family}-{year}-{model}-{seed}'/'model'
                    candidates.append((model,seed,root/'test_predictions.csv',root/'test_receipt.json',root/'preprocessing.json'))
            for fusion in protocol['fusions']:
                root = args.fusions/f'{family}-{year}-{fusion}'
                candidates.append((f'fusion_{fusion}',20261203,root/'predictions.csv',root/'receipt.json',None))
            daily_by_candidate = {}
            for model, seed, prediction_path, receipt_path, preprocessing in candidates:
                if not prediction_path.is_file():
                    summaries.append(dict(family=family,year=year,model=model,seed=seed,status='MISSING_CANDIDATE'))
                    continue
                predictions = pd.read_csv(prediction_path, parse_dates=['date'])
                receipt = read(receipt_path)
                if preprocessing:
                    state = read(preprocessing)
                    if model == 'gru':
                        from factorlab.research.model_benchmark.standard_worker import model_spec
                        from factorlab.models.factory import DEFAULT_CATALOG
                        spec = model_spec(read(args.original_panels/'protocol.json'), model, features, seed)
                        requirement = DEFAULT_CATALOG.resolve(model, spec.implementation_version).requirements(spec)
                        calendar = pd.DatetimeIndex(manifest['calendar'])
                        keys = pd.MultiIndex.from_frame(train[['date','symbol']])
                        positions = calendar.get_indexer(keys.get_level_values('date'))
                        offsets = positions[:,None]-np.arange(requirement.sequence_length-1,-1,-1)
                        valid = offsets >= 0
                        history_dates = calendar.to_numpy()[offsets.clip(0)]
                        symbols = np.broadcast_to(keys.get_level_values('symbol').to_numpy()[:,None],offsets.shape)
                        union = pd.MultiIndex.from_arrays([history_dates[valid],symbols[valid]],names=['date','symbol']).unique()
                        matrix = panel.set_index(['date','symbol'])[state['features']].reindex(union).to_numpy(dtype=requirement.dtype).astype(float)
                    else:
                        matrix = frame[state['features']].to_numpy(dtype=float)
                    means = np.nanmean(np.where(np.isfinite(matrix),matrix,np.nan),axis=0)
                    scales = np.nanstd(np.where(np.isfinite(matrix),matrix,np.nan),axis=0)
                    scales[scales==0]=1
                    if not np.allclose(means,state['means'],rtol=1e-10,atol=1e-12) or not np.allclose(
                            scales,state['scales'],rtol=1e-10,atol=1e-12):
                        raise ValueError('Reconstructed training reference differs from frozen preprocessing')
                # These descriptive test metrics use latest preserved outcomes.
                # Warning replay below applies an explicit hypothetical lag.
                scores = predictions.pivot(index='date',columns='symbol',values='score').reindex(index=dates,columns=assets)
                target = test.pivot(index='date',columns='symbol',values='economic_label').reindex_like(scores)
                daily = daily_diagnostics(scores,target,min_assets=protocol['minimum_assets'],groups=5)
                daily['family'],daily['year'],daily['model'],daily['seed']=family,year,model,seed
                daily['date']=daily.index
                all_daily.extend(daily.to_dict('records'))
                daily_by_candidate[model,seed]=daily
                if seed==20261203 and not model.startswith('fusion_'):
                    member_scores[model]=scores
                summaries.append(dict(family=family,year=year,model=model,seed=seed,status='OK',
                    rank_ic_mean=daily.rank_ic.mean(),rank_ic_std=daily.rank_ic.std(),
                    rank_ic_valid_days=int(daily.rank_ic.notna().sum()),ic_mean=daily.ic.mean(),
                    mean_label_coverage=daily.coverage.mean(),mean_group_spread=daily.top_bottom.mean(),
                    receipt_id=receipt['receipt_id'],prediction_path=str(prediction_path),
                    prediction_sha256=file_hash(prediction_path),score_semantics=receipt['provenance']['score_semantics']))
            if family == protocol['primary_scope']['family']:
                ranks = np.stack([v.rank(axis=1,pct=True).to_numpy() for v in member_scores.values()])
                drift_series['rank_disagreement']=np.nanmean(np.std(ranks,axis=0),axis=1)
                primary_signals[str(year)] = drift_series.reset_index(names='date').to_dict('records')
                for (model,seed), daily in daily_by_candidate.items():
                    if seed!=protocol['primary_scope']['seed'] or model not in protocol['models']:
                        continue
                    contrasts_one,evidence = forecast_contrasts(daily.rank_ic,drift_series,
                        future_days=protocol['future_quality_days'],recent_days=protocol['recent_quality_days'],
                        label_lag=protocol['historical_availability_lag_sessions'],
                        min_target_days=protocol['minimum_valid_target_days'],
                        min_train=protocol['minimum_training_origins'],calendar_days=protocol['fixed_calendar_days'])
                    contrasts_one['model'],contrasts_one['year']=model,year
                    contrasts_one['calendar_slot']=contrasts_one.date.map({d:offset+i for i,d in enumerate(dates)})
                    contrasts.extend(contrasts_one.to_dict('records'))
                offset += len(dates)
            print(json.dumps(dict(stage='historical',family=family,year=year,candidates=len(candidates))),flush=True)
    contrast_frame=pd.DataFrame(contrasts,columns=['date','signal','baseline','target','baseline_forecast',
        'augmented_forecast','loss_difference','training_origins','model','year','calendar_slot'])
    candidates=[dict(model=m,signal=s,baseline=b) for m in protocol['models'] for s in protocol['signals'] for b in protocol['baselines']]
    inference=infer_contrasts(contrast_frame,candidates,options=protocol['inference'],family_size=protocol['confirmatory_family_size'])
    save(out/'history.json',dict(protocol_identity=protocol_id,qualification=protocol['qualification'],
        summaries=summaries,snapshots=snapshots,references=identities,
        economic_status='DATA_LIMITED',prospective_observation_days_added=0))
    pd.DataFrame(all_daily).to_csv(out/'daily.csv',index=False)
    contrast_frame.to_csv(out/'warning-contrasts.csv',index=False)
    save(out/'warning.json',dict(protocol_identity=protocol_id,inference=inference,
        qualification='HYPOTHETICAL_AVAILABILITY_HISTORICAL_REPLAY',automatic_actions=False,
        target='FUTURE_PREDICTION_ORIGINS_NOT_LABEL_ARRIVALS'))
    save(out/'signals.json',primary_signals)
    save(out/'resources.json',resources(start,cpu,out))
    print(json.dumps(dict(stage='complete',summaries=len(summaries),contrasts=len(contrasts),output=str(out))),flush=True)


def dispatch(args):
    from factorlab.experiments.research_dispatch import dispatch as runner_dispatch
    source=args.output/'inputs'
    source.mkdir(parents=True,exist_ok=False)
    protocol=read(args.protocol)
    definition=dict(schema_version=1,qualification='SYNTHETIC_KNOWN_MECHANISM',protocol=protocol,
        as_of='2026-12-06T23:59:59Z',feature_id='synthetic-xz',data_id='synthetic-seed-2104',
        train_start='2020-01-01',train_end='2020-04-21',expected_assets=[f'S{i:03d}' for i in range(16)],mode='controlled')
    save(source/'definition.json',definition)
    save(source/'data.json',dict(schema_version=1))
    task=dict(id='controlled',entry='model_drift',parameters={},inputs=dict(definition='definition.json',data='data.json'),
        device='cpu',memory_budget_mb=2048,gpu_memory_limit_mb=None,timeout_seconds=1800,
        outputs=['definition.json','study.json'])
    import subprocess
    commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    manifest=dict(schema_version=1,commit=commit,timeout_seconds=1800,budget_cu=0,tasks=[task])
    save(source/'manifest.json',manifest)
    # The source tree identity and commit are pinned by the existing dispatch.
    result=runner_dispatch(source/'manifest.json',args.output/'dispatch')
    print(json.dumps(portable(result),indent=2))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['historical','dispatch'])
    parser.add_argument('--protocol',type=Path,default=ROOT/'docs/validation/p21-04/protocol.json')
    parser.add_argument('--panels',type=Path,default=Path('D:/Code/FactorLab-local/p21-04-panels-v1'))
    parser.add_argument('--original-panels',type=Path,default=Path('D:/Code/FactorLab-local/p20-r01-standard-common-v1'))
    parser.add_argument('--suite',type=Path,default=Path('D:/Code/FactorLab-local/p20-r01-standard-suite-v1'))
    parser.add_argument('--fusions',type=Path,default=Path('D:/Code/FactorLab-local/p20-r01-standard-fusions-v1'))
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    (historical if args.action=='historical' else dispatch)(args)


if __name__=='__main__':
    main()
