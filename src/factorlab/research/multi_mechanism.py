"""Frozen multi-market campaign adapters for existing Paper and Champion engines."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from typing import Any
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.dataset.identity import file_hash, json_hash
from factorlab.experiments.tracker import ExperimentTracker
from factorlab.forward.integrity import workflow_lock
from factorlab.research.automatic import write_json
from factorlab.research.champion import SelectionPolicy, ChampionSelector, objective
from factorlab.research.monte_carlo import _loss_tail


def walk_forward_dates(start, end, settings):
    """UTC half-open folds with disjoint scored tests and explicit empty gaps."""
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    day = pd.Timedelta(days=1)
    train_end = start + settings['initial_train_days'] * day
    folds = []
    while True:
        validation_start = train_end + settings['purge_days'] * day
        validation_end = validation_start + settings['validation_days'] * day
        test_start = validation_end + settings['embargo_days'] * day
        test_end = test_start + settings['test_days'] * day
        if test_end > end:
            break
        folds.append(dict(id=f'fold-{len(folds)+1:02d}',
            train=[start.isoformat(), train_end.isoformat()],
            validation=[validation_start.isoformat(), validation_end.isoformat()],
            test=[test_start.isoformat(), test_end.isoformat()]))
        train_end += settings['step_days'] * day
    return folds


def load_panel(path, definition):
    with np.load(path, allow_pickle=False) as data:
        dates = pd.to_datetime(data['timestamps'], utc=True)
        bars, funding = {}, {}
        for symbol in definition['symbols']:
            bars[symbol] = pd.DataFrame(data[f'bars_{symbol}'], index=dates,
                columns=['open', 'high', 'low', 'close', 'volume'])
            values = data[f'funding_{symbol}']
            funding[symbol] = pd.DataFrame({'timestamp':pd.to_datetime(values[:, 0].astype('int64'), unit='ms', utc=True),
                'rate':values[:, 1], 'mark':values[:, 2]})
    return bars, funding


def funding_events(frame):
    """Validate observed event identities without assigning missing source types."""
    from factorlab.integrations.binance.market import _decimal

    frame = frame.copy()
    frame['timestamp'] = pd.to_datetime(frame['timestamp'], utc=True)
    if 'rate_type' not in frame:
        frame['rate_type'] = pd.Series(pd.NA, index=frame.index, dtype='string')
    if (~frame.rate_type.isna() & ~frame.rate_type.isin(['Regular', 'Special'])).any():
        raise ValueError('unknown funding source rate_type')
    if frame.duplicated(['timestamp', 'rate_type']).any():
        raise ValueError('duplicate funding event identity')
    for value in frame['rate']:
        _decimal(str(value))
    return frame.sort_values('timestamp', kind='stable')


def signal_funding_events(frame):
    frame = funding_events(frame)
    if frame.timestamp.duplicated().any():
        # TODO: bind vendor Regular/Special settlement economics before aggregation.
        raise ValueError('same-time funding signal aggregation requires vendor economic contract')
    return frame


def known_funding(close, funding):
    result = pd.DataFrame(index=close.index, columns=close.columns, dtype=float)
    for symbol in close:
        events = signal_funding_events(funding[symbol]).set_index('timestamp').rate
        # At an open-labelled bar's close, only earlier settlements are known.
        result[symbol] = events.reindex(events.index.union(close.index)).ffill().reindex(close.index).shift(1)
    return result


def metrics(result, policy):
    daily = result['daily']
    returns = daily['return'].to_numpy()
    values = np.r_[1., np.cumprod(1 + returns)]
    _, cvar = _loss_tail(-returns, .95)
    return dict(score=objective(returns, policy), net_return=float(values[-1]-1),
        annual_mean_net_return=float(returns.mean()*365),
        annual_volatility=float(returns.std(ddof=1)*math.sqrt(365)),
        max_drawdown=float(-(values / np.maximum.accumulate(values)-1).min()),
        daily_cvar=float(max(0, cvar)), tail_observations=.05*len(returns), days=len(returns),
        # Capacity is not inferred from filled orders alone; populated by execution audit.
        capacity_usdt=result.get('capacity_usdt'), max_participation=result.get('max_participation'),
        trade_count=len(result['fills']), exit_failure_ratio=0. if not result['residuals'] else 1.,
        fees=float(result['metrics']['fees']), funding=float(result['metrics']['funding']),
        max_observed_gross=float(daily.gross.max()))


def _simulate(definition, bars, funding, weights, window, case):
    from factorlab.research.multi_mechanism_execution import replay
    costs = definition['execution']
    start, exclusive_end = map(pd.Timestamp, window)
    return replay(bars, weights, funding, definition['rules'], start,
        exclusive_end-pd.Timedelta(hours=1), capital=definition['initial_capital_usdt'],
        fee_rate=costs['fee_rate']*case['fee_multiplier'],
        slippage_bps=costs['slippage_bps']*case['slippage_multiplier'],
        participation=costs['participation']*case['capacity_multiplier'],
        fill_ratio=case['fill_ratio'], delay_bars=case['delay_bars'])


def _daily_nav(result):
    daily = result['daily']
    return pd.DataFrame({'date':daily.index.normalize().tz_localize(None),
                         'strategy_return':daily['return'].to_numpy()})


def run_history(definition, data_path, output, commit):
    """Select on each validation only, then score locked choices on its test."""
    from factorlab.research.multi_mechanism_signals import target_weights
    output = Path(output)
    bars, funding = load_panel(data_path, definition)
    consumption_window = ([definition['folds'][0]['test'][0],definition['folds'][-1]['test'][1]]
                          if definition['folds'] else None)
    registry_path = output/'oos-consumption-registry.json'
    if consumption_window:
        for symbol in definition['symbols']:
            evaluate_and_reserve_oos_freshness(market='BINANCE_USDM',symbol=symbol,
                test_window=consumption_window,source_kind='REAL_CANDIDATE',
                declared_oos_eligibility='HISTORICAL_REUSE_PSEUDO_OOS',
                declared_prior_studies=definition.get('prior_consumed_sources',[]),
                study_id=definition['study_id'],bars_sha256=definition['data_sha256'],
                funding_sha256=definition['data_sha256'],registry_path=registry_path)
    close = pd.DataFrame({s:f.close for s,f in bars.items()})
    rates = known_funding(close, funding)
    policy = SelectionPolicy(**definition['selection_policy'])
    registry = definition['candidate_registry']
    controls = definition['controls']
    results, rows, selections, failures = {}, [], [], []
    rank_returns = {i:[] for i in range(policy.max_finalists)}
    rank_metrics = {i:[] for i in range(policy.max_finalists)}
    base = definition['cost_cases'][0]
    generalization_rows, attribution_rows, regime_rows = [], [], []
    daily_market = close.resample('D').last().pct_change().mean(axis=1)
    trailing_vol = daily_market.rolling(20).std()
    first_train_end = pd.Timestamp(definition['folds'][0]['train'][1]) if definition['folds'] else close.index[0]
    high_vol_cutoff = float(trailing_vol.loc[trailing_vol.index < first_train_end].quantile(.75))
    trailing_market = (1+daily_market).rolling(30).apply(np.prod,raw=True)-1
    tracker = ExperimentTracker(output/'tracker')
    training_series = {}
    if definition['folds']:
        first_train = definition['folds'][0]['train']
        for candidate in registry:
            weights = target_weights(close, candidate, funding=rates).iloc[::definition['rebalance_hours']]
            result = _simulate(definition,bars,funding,weights,first_train,base)
            nav = _daily_nav(result)
            training_series[candidate['id']] = nav.set_index('date').strategy_return
    training_returns = pd.DataFrame(training_series)
    training_returns.to_csv(output/'training-returns.csv')
    for fold in definition['folds']:
        fold_root = output/fold['id']
        fold_root.mkdir()
        validation_scores = []
        for candidate in registry:
            identifier = candidate['id']
            weights = target_weights(close, candidate, funding=rates)
            weights = weights.iloc[::definition['rebalance_hours']]
            try:
                result = _simulate(definition, bars, funding, weights, fold['validation'], base)
                scored = metrics(result, policy)
                validation_scores.append((identifier, scored['score']))
                rows.append(dict(fold=fold['id'], candidate_id=identifier, stage='validation', case='base', **scored))
            except (ValueError, ArithmeticError) as exc:
                failures.append(dict(fold=fold['id'],candidate_id=identifier,stage='validation',error=repr(exc)))
        # Fixed maximum four finalists; failed candidates remain part of multiplicity.
        finalists = [identifier for identifier, score in sorted(validation_scores,
            key=lambda x:(-x[1] if x[1] is not None else math.inf, x[0]))[:policy.max_finalists]]
        frozen = dict(fold=fold, finalists=finalists, validation_scores=validation_scores,
                      candidate_registry_hash=json_hash(registry))
        write_json(fold_root/'locked-finalists.json', frozen)
        selections.append(frozen)
        # Lock is persisted before any test scoring; every control has the same test dates.
        active = [c for c in registry if c['id'] in finalists] + controls
        for candidate in active:
            identifier = candidate['id']
            weights = target_weights(close, candidate, funding=rates).iloc[::definition['rebalance_hours']]
            if candidate['mechanism'] == 'buy_hold':
                # Equal initial capital at this fold's start, then no rebalancing.
                before = pd.Timestamp(fold['test'][0])-pd.Timedelta(hours=1)
                weights = pd.DataFrame(1/len(close.columns),index=[before],columns=close.columns)
            for case in definition['cost_cases']:
                key = f"{fold['id']}-{identifier}-{case['id']}"
                try:
                    result = _simulate(definition, bars, funding, weights, fold['test'], case)
                    scored = metrics(result, policy)
                    root = fold_root/f"{identifier}-{case['id']}"
                    root.mkdir()
                    result['daily'].to_csv(root/'daily.csv')
                    result['fills'].to_csv(root/'fills.csv', index=False)
                    write_json(root/'metrics.json', scored)
                    for symbol, pnl in result['attribution'].items():
                        attribution_rows.append(dict(fold=fold['id'],candidate_id=identifier,
                            case=case['id'],symbol=symbol,net_pnl_usdt=pnl))
                    for timestamp, daily_row in result['daily'].iterrows():
                        date=timestamp.normalize()
                        state=('high_volatility' if trailing_vol.get(date,0)>high_vol_cutoff else
                               'bull' if trailing_market.get(date,0)>.05 else
                               'bear' if trailing_market.get(date,0)<-.05 else 'range')
                        regime_rows.append(dict(fold=fold['id'],candidate_id=identifier,case=case['id'],
                            date=date.isoformat(),state=state,net_return=float(daily_row['return'])))
                    rows.append(dict(fold=fold['id'],candidate_id=identifier,stage='test',case=case['id'],**scored))
                    results.setdefault((identifier, case['id']), []).append(_daily_nav(result).assign(fold=fold['id']))
                    if case['id'] == 'base' and identifier in finalists:
                        rank = finalists.index(identifier)
                        rank_returns[rank].append(_daily_nav(result).assign(fold=fold['id']))
                        rank_metrics[rank].append(scored)
                except (ValueError, ArithmeticError) as exc:
                    failures.append(dict(fold=fold['id'],candidate_id=identifier,stage='test',case=case['id'],error=repr(exc)))
                    continue
                tracker.create_experiment(key, dict(model='multi_mechanism', parameters=candidate,
                    factors=[], dataset={'data_sha256':definition['data_sha256']}, label={'holding':'next_open'},
                    windows={k:fold[k] for k in ('train','validation','test')},
                    walk_forward=definition['walk_forward'], costs={**definition['execution'],**case}))
                tracker.append_run(key, key, **dict(status='SUCCEEDED', test_status='SUCCEEDED',
                    qualification='REAL_CANDIDATE', code={'commit':commit,'tree':None},
                    environment={'engine':'PaperBroker','device':'cpu'}, command=['factorlab-research','multi_mechanism'],
                    validation={'oos_eligibility':'HISTORICAL_REUSE_PSEUDO_OOS'},
                    prediction_metrics={}, portfolio_metrics=scored,
                    artifacts={'daily':{'path':str((root/'daily.csv').resolve())}},
                    timestamp=datetime.now(timezone.utc).isoformat()))
            if identifier in finalists:
                subsets = [('single-'+s,[s]) for s in close.columns]
                subsets += [('leave-out-'+s,[a for a in close.columns if a != s]) for s in close.columns]
                for universe, symbols in subsets:
                    subset_close = close[symbols]
                    subset_weights = target_weights(subset_close, candidate, funding=rates[symbols]).iloc[::definition['rebalance_hours']]
                    try:
                        transferred = _simulate(definition, {s:bars[s] for s in symbols},
                            {s:funding[s] for s in symbols}, subset_weights, fold['test'], base)
                        generalization_rows.append(dict(fold=fold['id'], candidate_id=identifier,
                            universe=universe, **metrics(transferred,policy)))
                    except (ValueError, ArithmeticError) as exc:
                        failures.append(dict(fold=fold['id'],candidate_id=identifier,
                            stage='generalization',universe=universe,error=repr(exc)))
    pd.DataFrame(generalization_rows).to_csv(output/'generalization.csv',index=False)
    pd.DataFrame(attribution_rows).to_csv(output/'attribution.csv',index=False)
    pd.DataFrame(regime_rows).to_csv(output/'regimes.csv',index=False)
    pd.DataFrame(rows).to_csv(output/'candidate-results.csv', index=False)
    write_json(output/'failures.json', failures)
    write_json(output/'folds.json', selections)
    # Correlation uses a common calendar only; absent finalist windows are not filled with cash.
    series = {identifier:pd.concat(parts).set_index('date').strategy_return
              for (identifier,case),parts in results.items() if case == 'base'}
    returns = pd.DataFrame(series)
    returns.to_csv(output/'oos-returns.csv')
    returns.corr(min_periods=30).to_csv(output/'correlation.csv')
    tails = returns.where(returns.le(returns.quantile(.05)))
    tails.corr(min_periods=5).to_csv(output/'tail-correlation.csv')
    selection = None
    if ('CASH', 'base') in results:
        cash_nav = pd.concat(results[('CASH', 'base')], ignore_index=True)
        cash = {'candidate':{'candidate_id':'CASH'}, 'nav':cash_nav,
                'metrics':{'score':0.}}
        challengers = []
        for rank, parts in rank_returns.items():
            if len(parts) != len(definition['folds']):
                continue
            nav = pd.concat(parts, ignore_index=True)
            r = nav.strategy_return.to_numpy()
            values = np.r_[1., np.cumprod(1+r)]
            _, cvar = _loss_tail(-r, .95)
            group = rank_metrics[rank]
            m = dict(score=objective(r, policy), net_return=float(values[-1]-1),
                max_drawdown=float(-(values/np.maximum.accumulate(values)-1).min()),
                daily_cvar=float(max(0,cvar)), max_participation=max((x['max_participation'] or 0) for x in group),
                capacity_usdt=min((x['capacity_usdt'] or 0) for x in group),
                days=len(r),tail_observations=.05*len(r),trade_count=sum(x['trade_count'] for x in group),
                exit_failure_ratio=max(x['exit_failure_ratio'] for x in group))
            challengers.append({'candidate':{'candidate_id':f'VALIDATION_RANK_{rank+1}'},'metrics':m,'nav':nav})
            nav.to_csv(output/f'walk-forward-rank-{rank+1}.csv',index=False)
        selection = ChampionSelector(policy).select(cash, challengers,
            family_size=definition['family_size'],oos_eligibility='HISTORICAL_REUSE_PSEUDO_OOS')
        write_json(output/'champion-cash-comparison.json',selection)
    from factorlab.research.multi_mechanism_risk import run_risk
    risk_report = run_risk(returns.drop(columns=['CASH','BH'],errors='ignore'),
                          training_returns,output/'risk',device='cpu')
    report = dict(study_id=definition['study_id'], status='INCONCLUSIVE',
        independent_oos='INSUFFICIENT_FRESH_OOS', deployment_candidate=None,
        completed_test_cells=sum(r['stage']=='test' for r in rows), failed_cells=len(failures),
        folds=len(selections), historical_execution_qualification=definition['execution']['historical_rules_status'],
        reasons=['post_candidate_freeze_independent_oos_not_accumulated'],
        full_family_size=definition['family_size'], source_commit=commit)
    write_json(output/'report.json',report)
    if consumption_window:
        for symbol in definition['symbols']:
            complete_oos_registry_entry(registry_path=registry_path,study_id=definition['study_id'],
                market='BINANCE_USDM',symbol=symbol,test_window=consumption_window,
                promoted=False,verdict='INCONCLUSIVE')
    return report


def run_registered(definition_path, data_path, output, *, stage, device, commit):
    definition = json.loads(Path(definition_path).read_text(encoding='utf-8'))
    if definition['status'] != 'FROZEN' or definition['data_sha256'] != file_hash(data_path):
        raise ValueError('Frozen definition and pinned research data required')
    if stage != 'history' or device != 'cpu':
        raise ValueError('Historical Paper execution requires CPU; risk uses existing MonteCarloRunner entries')
    return run_history(definition, data_path, output, commit)


# TODO: migrate the campaign ledger with its remaining registered consumers.
OOS_REGISTRY_SCHEMA = "FACTORLAB_OOS_CONSUMPTION_REGISTRY_V1"

KNOWN_CONSUMED_HISTORY_END_UTC: dict[tuple[str, str], str] = {
    ("BINANCE_USDM", "NVDAUSDT"): "2026-11-22",
}

KNOWN_PRIOR_STUDIES: dict[tuple[str, str], list[str]] = {
    ("BINANCE_USDM", "NVDAUSDT"): ["P7-R04B", "P7-R09", "P8-R07", "P8-R08", "P8-R09", "P8-R10"],
}

def _atomic_write_json(path: Path, payload: Any) -> None:
    import tempfile

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, sort_keys=True, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def evaluate_and_reserve_oos_freshness(
    *,
    market: str,
    symbol: str,
    test_window: list[str],
    source_kind: str,
    declared_oos_eligibility: str,
    declared_prior_studies: list[str],
    study_id: str,
    bars_sha256: str,
    funding_sha256: str,
    registry_path: Path | None,
    audit: bool = False,
) -> tuple[str, list[str], dict[str, Any]]:
    """Verify OOS freshness against known history and cross-study consumption registry.

    Rules:
    1. REAL_CANDIDATE overlapping KNOWN_CONSUMED_HISTORY_END_UTC can NEVER claim FRESH_UNCONSUMED_OOS.
    2. REAL_CANDIDATE overlapping any previously consumed [test_start, test_end] in the shared registry
       (even partial overlap, new state_path, new study_id, or re-exported files) is downgraded to
       HISTORICAL_REUSE_PSEUDO_OOS.
    3. Non-audit REAL_CANDIDATE runs atomically record a TEST_RESERVED entry BEFORE test execution.
    4. audit=True (independent replay) NEVER mutates the consumption registry.
    """
    test_start, test_end = str(test_window[0]), str(test_window[1])
    ts_start, ts_end = pd.Timestamp(test_start), pd.Timestamp(test_end)
    effective = declared_oos_eligibility
    prior_studies = list(declared_prior_studies)
    blocked_reasons: list[str] = []
    overlapping_entries: list[dict[str, Any]] = []

    if source_kind == "REAL_CANDIDATE":
        known_end = KNOWN_CONSUMED_HISTORY_END_UTC.get((market, symbol))
        if known_end is not None and ts_start <= pd.Timestamp(known_end):
            if effective == "FRESH_UNCONSUMED_OOS":
                effective = "HISTORICAL_REUSE_PSEUDO_OOS"
            blocked_reasons.append(f"overlaps_known_consumed_history_through_{known_end}")
            for s in KNOWN_PRIOR_STUDIES.get((market, symbol), []):
                if s not in prior_studies:
                    prior_studies.append(s)

    registry_recorded = False
    if not audit and source_kind == "REAL_CANDIDATE" and registry_path is not None:
        reg_path = Path(registry_path).resolve()
        reg_path.parent.mkdir(parents=True, exist_ok=True)
        with workflow_lock(reg_path.with_suffix(reg_path.suffix + ".lock")):
            if reg_path.exists():
                reg = json.loads(reg_path.read_text(encoding="utf-8"))
                if reg.get("schema") != OOS_REGISTRY_SCHEMA or not isinstance(reg.get("entries"), list):
                    raise ValueError("corrupt cross-study OOS consumption registry")
            else:
                reg = {"schema": OOS_REGISTRY_SCHEMA, "entries": []}

            for entry in reg["entries"]:
                if entry.get("market") != market or entry.get("symbol") != symbol:
                    continue
                if entry.get("source_kind") != "REAL_CANDIDATE":
                    continue
                e_start = pd.Timestamp(entry["test_start"])
                e_end = pd.Timestamp(entry["test_end"])
                if e_start <= ts_end and ts_start <= e_end:
                    overlapping_entries.append(
                        {
                            "study_id": entry["study_id"],
                            "test_start": entry["test_start"],
                            "test_end": entry["test_end"],
                            "status": entry.get("status"),
                        }
                    )
            if overlapping_entries:
                if effective == "FRESH_UNCONSUMED_OOS":
                    effective = "HISTORICAL_REUSE_PSEUDO_OOS"
                blocked_reasons.append("overlaps_prior_consumed_oos_registry_entry")
                for ov in overlapping_entries:
                    if ov["study_id"] not in prior_studies:
                        prior_studies.append(ov["study_id"])

            reg["entries"].append(
                {
                    "market": market,
                    "symbol": symbol,
                    "test_start": test_start,
                    "test_end": test_end,
                    "study_id": study_id,
                    "source_kind": source_kind,
                    "status": "TEST_RESERVED",
                    "declared_oos_eligibility": declared_oos_eligibility,
                    "effective_oos_eligibility": effective,
                    "bars_sha256": bars_sha256,
                    "funding_sha256": funding_sha256,
                    "reserved_at_utc": datetime.now(timezone.utc).isoformat(),
                }
            )
            _atomic_write_json(reg_path, reg)
            registry_recorded = True

    audit_info = {
        "declared_oos_eligibility": declared_oos_eligibility,
        "effective_oos_eligibility": effective,
        "downgraded": effective != declared_oos_eligibility,
        "blocked_reasons": blocked_reasons,
        "known_consumed_through": KNOWN_CONSUMED_HISTORY_END_UTC.get((market, symbol)) if source_kind == "REAL_CANDIDATE" else None,
        "overlapping_registry_entries": overlapping_entries,
        "registry_path": str(Path(registry_path).resolve()) if (registry_path is not None and not audit) else None,
        "registry_recorded": registry_recorded,
        "audit_mode": bool(audit),
    }
    return effective, prior_studies, audit_info

def complete_oos_registry_entry(
    *,
    registry_path: Path | None,
    study_id: str,
    market: str,
    symbol: str,
    test_window: list[str],
    promoted: bool,
    verdict: str,
    audit: bool = False,
) -> None:
    """Mark the reserved OOS registry entry as COMPLETED without deleting history."""
    if audit or registry_path is None:
        return
    reg_path = Path(registry_path).resolve()
    if not reg_path.exists():
        return
    with workflow_lock(reg_path.with_suffix(reg_path.suffix + ".lock")):
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
        for entry in reversed(reg.get("entries", [])):
            if (
                entry.get("study_id") == study_id
                and entry.get("market") == market
                and entry.get("symbol") == symbol
                and entry.get("test_start") == str(test_window[0])
                and entry.get("test_end") == str(test_window[1])
                and entry.get("status") == "TEST_RESERVED"
            ):
                entry["status"] = "COMPLETED"
                entry["promoted"] = bool(promoted)
                entry["verdict"] = str(verdict)
                entry["completed_at_utc"] = datetime.now(timezone.utc).isoformat()
                break
        _atomic_write_json(reg_path, reg)
