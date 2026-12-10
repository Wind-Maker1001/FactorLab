"""Causal alpha scores and caller-bound staged research/account execution."""
import numpy as np
import pandas as pd
from factorlab.compute.operators import beta as market_beta, residual_returns, returns as price_returns
from factorlab.factors.market import funding_sum
from factorlab.research.cross_sectional_data import settled_funding, PreparedMarketPanel
from factorlab.research.cross_sectional_factors import definitions, factors
from factorlab.portfolio.construction import construct_targets
from datetime import datetime, timezone
from hashlib import sha256
from importlib.resources import files as package_files
import json
from pathlib import Path
import shutil
from types import SimpleNamespace
from factorlab.dataset.identity import file_hash
from factorlab.experiments.research_tasks import panel_input_root
from factorlab.metrics.robustness import RobustnessOptions, holm_adjust, mean_uncertainty
from factorlab.research.cross_sectional_data import eligibility, load_public_panel
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
from factorlab.research.cross_sectional_factors import forward_labels, mature_slice
from factorlab.metrics.risk import crypto_daily_performance as performance
from factorlab.research.cross_sectional_statistics import daily_diagnostics, summarize
from factorlab.research.monte_carlo import _loss_tail

def mechanism_scores(panel, eligible):
    """Use completed bars and funding published strictly before the next open.

    Residuals subtract the equal-weight eligible market using the beta estimated
    one hour earlier. Funding ranks and breadth are cross-sectional observations
    at the decision, not regimes fitted to subsequent returns.
    """
    panel = PreparedMarketPanel(panel, ('close', 'quote_volume', 'volume', 'high', 'low'))
    close = panel.field('close').reindex_like(eligible)
    returns = price_returns(close)
    market = returns.where(eligible).mean(axis=1)
    beta = market_beta(returns, market, 720)
    residual = residual_returns(returns, market, beta, lag=1)
    residual_vol = residual.rolling(720).std().replace(0, np.nan)
    residual_week = residual.rolling(168).sum()
    continuation = residual.shift(24).rolling(144).sum() / (residual_vol * np.sqrt(144))
    _, funding = settled_funding(panel, close.index)
    funding_week = funding - funding.shift(168)
    funding_rank = funding_week.where(eligible).rank(axis=1, pct=True) - .5
    residual_rank = residual_week.where(eligible).rank(axis=1, pct=True) - .5
    disagreement = (funding_rank * residual_rank).lt(0)
    crowding = (-funding_rank * residual_rank.abs()).where(disagreement, 0.)
    crowding = crowding.where(funding_week.notna() & residual_week.notna())
    amount = panel.field('quote_volume').reindex_like(close)
    volume_ratio = amount.rolling(24).mean() / amount.shift(24).rolling(168).mean().replace(0, np.nan)
    breadth = close.pct_change(168, fill_method=None).where(eligible)
    breadth = breadth.gt(0).where(breadth.notna()).mean(axis=1)
    reversal = -residual.rolling(24).sum() / (residual_vol * np.sqrt(24))
    reversal *= np.log(volume_ratio).clip(lower=0)
    reversal = reversal.mul(breadth.between(.3, .7).astype(float), axis=0)
    output = {
        'residual_continuation': continuation,
        'crowding_failed_trend': crowding,
        'isolated_liquidity_reversal': reversal,
    }
    controls = {'skip_momentum_168', 'funding_sum_168', 'funding_momentum_168', 'residual_reversal_24'}
    output.update(factors(panel, eligible, [spec for spec in definitions() if spec['id'] in controls]))
    output['negative_funding_sum_168'] = -output.pop('funding_sum_168')
    return ({key: value.replace([np.inf, -np.inf], np.nan).where(eligible)
             for key, value in output.items()}, returns.rolling(720).std(), beta, breadth)


def funding_carry_scores(panel, eligible):
    """The fixed negative funding control, shared with incremental execution."""
    _, cumulative = settled_funding(panel, eligible.index)
    return -funding_sum(cumulative.reindex_like(eligible), 168).where(eligible)


def signed_targets(scores, volatility, beta, settings, *, initial_state=None, return_state=False):
    """Zero-information dates liquidate rather than rank arbitrary tied assets."""
    informative = scores.nunique(axis=1).ge(settings['minimum_distinct_scores'])
    rank = scores.rank(axis=1, pct=True).where(informative, axis=0)
    target = construct_targets(rank, volatility, beta, method=settings['method'],
        k=settings['k'], gross=settings['gross'], rebalance_days=settings['rebalance_days'],
        initial_state=initial_state, return_state=return_state)
    continuation = None
    if return_state:
        target, continuation = target
    ordinal = (initial_state or {}).get('ordinal', 0)
    scheduled = (np.arange(len(target)) + ordinal) % settings['rebalance_days'] == 0
    preceding = target.shift()
    if initial_state and len(target):
        preceding.iloc[0] = pd.Series(initial_state['previous']).reindex(target.columns).to_numpy()
    changed = target.ne(preceding).any(axis=1)
    result = target.loc[scheduled | changed]
    if return_state:
        continuation['ordinal'] = ordinal + len(target)
        return result, continuation
    return result


def frictional_screen(targets, panel, start, end, *, fee_rate, slippage_bps):
    """Daily open-to-open notional approximation, not a margin account.

    Weights drift with observed price returns between the fixed rebalance dates;
    transaction costs reduce wealth at rebalance and terminal liquidation. Funding
    uses each observed event's settlement mark, not its daily close. Entry-notional
    collateral, lot rounding, capacity and order rejection belong to account replay.
    Missing held-asset prices or settlement marks reject this approximation.
    """
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    opens = panel.field('open')
    times = pd.date_range(start, end, freq='D')
    if times[-1] != end:
        raise ValueError('daily screen requires midnight UTC boundaries')
    terminal_close = panel.field('close').loc[end-pd.Timedelta(hours=1)]
    opens = pd.concat([opens.loc[opens.index < end], terminal_close.to_frame(end).T])
    aligned = targets.reindex(columns=opens.columns, fill_value=0.).reindex(
        times[:-1]-pd.Timedelta(hours=1), method='ffill')
    holdings = pd.Series(0., index=opens.columns)
    wealth = 1.
    fee = fee_rate + slippage_bps / 10000
    records, contributions = [], []
    for now, later in zip(times[:-1], times[1:]):
        prices = opens.loc[now]
        next_prices = opens.loc[later]
        requested = aligned.loc[now-pd.Timedelta(hours=1)]
        if not np.isfinite(requested.to_numpy()).all():
            raise ValueError('targets must include explicit cash weights')
        change_date = now == start or now-pd.Timedelta(hours=1) in targets.index
        opening_cost, turnover = 0., 0.
        units = holdings.copy()
        if change_date:
            traded = requested - holdings
            turnover = float(traded.abs().sum())
            opening_cost = turnover * fee
            units = requested.copy()
        active = units.ne(0)
        if not prices[active].gt(0).all() or not next_prices[active].gt(0).all():
            raise ValueError('held screen asset has no positive observed open')
        pnl = units * (next_prices / prices - 1).fillna(0)
        funding_pnl = pd.Series(0., index=opens.columns)
        for symbol in opens.columns[active]:
            events = panel.funding[symbol]
            # An opening settlement belongs to inherited inventory, not new units.
            opening = events.loc[events.timestamp.eq(now)]
            inside = events.loc[events.timestamp.gt(now) & events.timestamp.lt(later)]
            if opening.mark.isna().any() or inside.mark.isna().any():
                raise ValueError('observed funding settlement has no mark')
            funding_pnl[symbol] = -units[symbol] / prices[symbol] * float((inside.rate*inside.mark).sum())
        # Opening settlements on positions exited at this open must also be paid.
        for symbol in opens.columns[holdings.ne(0)]:
            events = panel.funding[symbol]
            opening = events.loc[events.timestamp.eq(now)]
            if opening.mark.isna().any():
                raise ValueError('opening funding settlement has no mark')
            funding_pnl[symbol] -= holdings[symbol] / prices[symbol] * float((opening.rate*opening.mark).sum())
        gross = float(pnl.sum())
        funding_return = float(funding_pnl.sum())
        net = gross + funding_return - opening_cost
        terminal_cost = 0.
        if later == end:
            for symbol in opens.columns[active]:
                events = panel.funding[symbol]
                terminal = events.loc[events.timestamp.eq(later)]
                if terminal.mark.isna().any():
                    raise ValueError('terminal funding settlement has no mark')
                value = -units[symbol] / prices[symbol] * float((terminal.rate*terminal.mark).sum())
                funding_pnl[symbol] += value
                funding_return += value
                net += value
            terminal_cost = float((units * (next_prices/prices).fillna(1)).abs().sum()) * fee
            net -= terminal_cost
        if 1 + net <= 0:
            raise ValueError('notional screen exhausted wealth; account return unavailable')
        contributions.append(dict(timestamp=now, **((pnl+funding_pnl)*wealth).to_dict()))
        records.append(dict(timestamp=now, gross_return=gross, funding_return=funding_return,
            trading_cost=opening_cost+terminal_cost, turnover=turnover,
            net_return=net, nav=wealth*(1+net), gross_exposure=float(units.abs().sum()),
            net_exposure=float(units.sum())))
        wealth *= 1 + net
        holdings = units * (next_prices/prices).fillna(1) / (1+net)
    return pd.DataFrame(records).set_index('timestamp'), pd.DataFrame(contributions).set_index('timestamp')



def source_hash(name):
    return sha256(package_files("factorlab").joinpath(name.removeprefix("factorlab/")).read_bytes()).hexdigest()

def records(frame):
    return json.loads(frame.to_json(orient='records', date_format='iso'))

def freeze(args):
    from factorlab.research.automatic import write_json
    config = json.loads(args.config.read_text(encoding='utf-8'))
    manifest = args.data/'qualification_manifest.json'
    acquired = json.loads(manifest.read_text(encoding='utf-8'))
    if set(acquired['symbols']) != set(config['data']['symbols']):
        raise ValueError('acquired universe differs from pre-outcome specification')
    files = [manifest]
    for symbol in acquired['symbols']:
        files.extend((args.data/symbol/name) for name in ('bars_1h.parquet', 'funding.parquet'))
        rules = args.data/symbol/'current_rules.json'
        if rules.exists():
            files.append(rules)
    contract = dict(config=config, frozen_utc=datetime.now(timezone.utc).isoformat(),
        data_root=str(args.data.resolve()), config_sha256=file_hash(args.config),
        input_identity={p.relative_to(args.data).as_posix(): file_hash(p) for p in files},
        source_identity={name: source_hash(name) for name in args.source_names},
        code_commit=args.commit,
        status='FROZEN_BEFORE_NEW_FACTOR_OUTCOMES')
    if args.terminal_funding is not None:
        terminal_files = [args.terminal_funding/'qualification_manifest.json']
        terminal_files.extend(args.terminal_funding/s/'funding.parquet' for s in acquired['symbols'])
        contract['terminal_funding_root'] = str(args.terminal_funding.resolve())
        contract['terminal_funding_identity'] = {
            p.relative_to(args.terminal_funding).as_posix(): file_hash(p) for p in terminal_files}
    args.output.mkdir(parents=True, exist_ok=True)
    write_json(args.output/'contract.json', contract)
    print(json.dumps(dict(stage='freeze', output=str(args.output), files=len(files))), flush=True)

def inputs(output, *, data_root=None, terminal_root=None):
    contract = json.loads((output/'contract.json').read_text(encoding='utf-8'))
    data = Path(data_root) if data_root is not None else Path(contract['data_root'])
    for name, identity in contract['input_identity'].items():
        if file_hash(data/name) != identity:
            raise ValueError('frozen input changed: '+name)
    for name, identity in contract['source_identity'].items():
        if source_hash(name) != identity:
            raise ValueError('frozen source changed: '+name)
    panel = load_public_panel(data)
    if 'terminal_funding_root' in contract:
        terminal = Path(terminal_root) if terminal_root is not None else Path(contract['terminal_funding_root'])
        for name, identity in contract['terminal_funding_identity'].items():
            if file_hash(terminal/name) != identity:
                raise ValueError('terminal funding source changed: '+name)
        end = pd.Timestamp(contract['config']['data']['end'])
        for symbol, events in panel.funding.items():
            tail = pd.read_parquet(terminal/symbol/'funding.parquet').rename(columns={
                'funding_time': 'timestamp', 'funding_rate': 'rate', 'mark_price': 'mark'})
            tail['timestamp'] = pd.to_datetime(tail.timestamp, utc=True)
            tail[['rate', 'mark']] = tail[['rate', 'mark']].astype(float)
            panel.funding[symbol] = pd.concat([events.loc[events.timestamp < end],
                tail.loc[tail.timestamp >= end]], ignore_index=True)
    return contract, panel

def metrics(values, market=None):
    result = performance(values, market)
    if result['status'] == 'OK':
        var, cvar = _loss_tail(-np.asarray(values, dtype=float), .95)
        result.update(var_95_loss=var, cvar_95_loss=cvar)
        del result['var_95'], result['cvar_95']
    return result

def make_targets(panel, config):
    allowed = eligibility(panel, **config['universe'])
    _, _, _, qualification = prepare_execution_panel(panel, *config['data_range'])
    executable = allowed.columns
    # Source admissions remain separate from execution qualification.
    raw_scores, volatility, beta, breadth = mechanism_scores(panel, allowed)
    scores = {key: value.rank(axis=1, pct=True) for key, value in raw_scores.items()}
    decisions = allowed.index[allowed.index.hour == config['decision_hour_utc']]
    targets = {}
    for key, score in scores.items():
        decision_scores = score.reindex(index=decisions, columns=executable)
        decision_scores = decision_scores.where(decision_scores.notna().sum(axis=1)
            .ge(config['minimum_assets']), axis=0)
        targets[key] = signed_targets(decision_scores,
            volatility.reindex_like(decision_scores), beta.reindex_like(decision_scores), config['portfolio'])
    eligible_exec = allowed.reindex(index=decisions, columns=executable)
    complete = eligible_exec.sum(axis=1).ge(config['minimum_assets'])
    equal = eligible_exec.astype(float).div(eligible_exec.sum(axis=1).replace(0, np.nan), axis=0).fillna(0)
    inverse = (1/volatility.reindex_like(eligible_exec)).where(eligible_exec)
    inverse = inverse.div(inverse.sum(axis=1), axis=0).fillna(0)
    for name, weights in [('DYNAMIC_EQUAL_WEIGHT', equal), ('DYNAMIC_INVERSE_VOLATILITY', inverse)]:
        weights = (weights*config['portfolio']['gross']).where(complete, 0., axis=0)
        targets[name] = weights.iloc[::config['portfolio']['rebalance_days']]
    targets['CASH'] = equal*0
    return scores, targets, breadth, qualification

def evaluate_window(output, name, config, panel, scores, targets, breadth):
    from factorlab.research.automatic import write_json
    start, end = config['windows'][name]
    root = output/name
    root.mkdir()
    labels = forward_labels(panel, config['horizon_days'])
    diagnostics, inference_rows, screens, summaries = {}, [], {}, []
    errors = []
    for key, score in scores.items():
        values = mature_slice(score.loc[score.index.hour == config['decision_hour_utc']],
                              start, end, config['horizon_days'])
        daily = daily_diagnostics(values, labels, min_assets=config['minimum_assets'], groups=config['groups'])
        daily.to_csv(root/(key+'-factor.csv'))
        diagnostics[key] = daily
        inference_rows.extend(dict(candidate=key, window=name, **row) for row in summarize(daily,
            horizon_days=config['horizon_days'], identity=config['study']+'/'+name+'/'+key,
            inference=config['inference']))
    for key, target in targets.items():
        for case in config['cost_cases'][:2]:
            try:
                daily, contribution = frictional_screen(target, panel, start, end,
                    fee_rate=config['execution']['fee_rate']*case['fee_multiplier'],
                    slippage_bps=config['execution']['slippage_bps']*case['slippage_multiplier'])
            except ValueError as exc:
                errors.append(dict(candidate=key, case=case['id'], reason=str(exc)))
                continue
            daily.to_csv(root/(key+'-'+case['id']+'-screen.csv'))
            contribution.to_csv(root/(key+'-'+case['id']+'-contribution.csv'))
            screens[key, case['id']] = daily
            perf = metrics(daily.net_return)
            total = contribution.sum()
            abs_total = float(total.abs().sum())
            concentration = float(total.abs().max()/abs_total) if abs_total else 0.
            summaries.append(dict(candidate=key, case=case['id'], window=name, **perf,
                turnover=float(daily.turnover.sum()), cost_fraction_sum=float(daily.trading_cost.sum()),
                funding_fraction_sum=float(daily.funding_return.sum()),
                max_absolute_contribution_share=concentration,
                top_contributor=total.abs().idxmax(),
                approximation='DAILY_NOTIONAL_SCREEN_NOT_MARGIN_ACCOUNT'))
    options = RobustnessOptions(holding_days=config['horizon_days'], **config['inference'])
    for mechanism in config['mechanisms']:
        key, control = mechanism['id'], mechanism['control']
        if (key, 'base') in screens and (control, 'base') in screens:
            excess = screens[key, 'base'].net_return - screens[control, 'base'].net_return
            evidence = mean_uncertainty(excess.to_numpy(), signal_dates=len(excess), options=options,
                                       identity=config['study']+'/'+name+'/'+key+'/net_excess')
            inference_rows.append(dict(candidate=key, window=name,
                metric='net_excess_over_mechanism_control', **evidence))
    inference = pd.DataFrame(inference_rows)
    candidates = [m['id'] for m in config['mechanisms']]
    primary = inference.candidate.isin(candidates)
    inference.loc[primary, 'holm_p_value'] = holm_adjust(
        inference.loc[primary, 'hac_p_value'], family_size=config['primary_family']['size_per_selection_window'])
    inference.to_csv(root/'inference.csv', index=False)
    summary = pd.DataFrame(summaries)
    for index, row in summary.iterrows():
        benchmark = screens.get(('DYNAMIC_EQUAL_WEIGHT', row['case']))
        if benchmark is not None:
            baseline = metrics(benchmark.net_return)
            summary.loc[index, 'excess_annual_return_over_equal_weight'] = row.annual_return-baseline['annual_return']
            values = screens[row.candidate, row['case']].net_return
            summary.loc[index, 'market_beta'] = metrics(values, benchmark.net_return).get('market_beta')
    summary.to_csv(root/'screen-summary.csv', index=False)
    segments = []
    for (key, case), daily in screens.items():
        for label, group in daily.groupby(pd.Grouper(freq='90D', origin=pd.Timestamp(start))):
            segments.append(dict(candidate=key, case=case, segment_start=label.isoformat(),
                segment_end=(group.index[-1]+pd.Timedelta(days=1)).isoformat(), **metrics(group.net_return)))
        for year, group in daily.groupby(daily.index.year):
            segments.append(dict(candidate=key, case=case, year=int(year), **metrics(group.net_return)))
    pd.DataFrame(segments).to_csv(root/'fixed-policy-stability.csv', index=False)
    stacked = {key: mature_slice(value.loc[value.index.hour == config['decision_hour_utc']],
        start, end, config['horizon_days']).stack() for key, value in scores.items()}
    pd.DataFrame(stacked).corr().to_csv(root/'score-correlations.csv')
    write_json(root/'screen-errors.json', errors)
    state = breadth.loc[(breadth.index >= pd.Timestamp(start)) & (breadth.index < pd.Timestamp(end))]
    state.rename('breadth').to_csv(root/'causal-breadth.csv')
    return inference, summary, diagnostics

def screen(args):
    from factorlab.research.automatic import write_json
    contract, panel = inputs(args.output, data_root=getattr(args, 'data', None),
        terminal_root=getattr(args, 'terminal_funding', None))
    config = dict(contract['config'])
    config['data_range'] = [config['windows']['research'][0], config['data']['end']]
    scores, targets, breadth, qualification = make_targets(panel, config)
    target_root = args.output/'targets'
    target_root.mkdir()
    for key, target in targets.items():
        target.to_parquet(target_root/(key+'.parquet'))
    write_json(args.output/'execution-qualification.json', json.loads(pd.DataFrame(qualification).to_json(orient='records')))
    pd.DataFrame(panel.qualification).to_json(args.output/'source-qualification.json', orient='records', date_format='iso', indent=2)
    for window in ('research', 'validation'):
        inference, summary, diagnostics = evaluate_window(args.output, window, config, panel, scores, targets, breadth)
    selected, decisions = [], []
    for mechanism in config['mechanisms']:
        key, control = mechanism['id'], mechanism['control']
        rows = inference.loc[inference.candidate.eq(key)].set_index('metric')
        base = summary.loc[summary.candidate.eq(key) & summary.case.eq('base')]
        baseline = summary.loc[summary.candidate.eq(control) & summary.case.eq('base')]
        gate = config['selection']
        excess = rows.loc[rows.index == 'net_excess_over_mechanism_control']
        passes = (len(base) == len(baseline) == len(excess) == 1
            and diagnostics[key].coverage.mean() >= gate['coverage_min']
            and diagnostics[key].rank_ic.mean() > gate['rank_ic_mean_min']
            and diagnostics[key].top_bottom.mean() > gate['top_bottom_mean_min']
            and base.iloc[0].net_return > gate['net_return_min']
            and base.iloc[0].net_return > baseline.iloc[0].net_return
            and excess.iloc[0]['mean'] > gate['net_excess_min']
            and excess.iloc[0].holm_p_value <= gate['holm_p_max'])
        decisions.append(dict(candidate=key, selected=bool(passes)))
        if passes:
            selected.append(key)
    write_json(args.output/'validation-selection-lock.json', dict(
        frozen_utc=datetime.now(timezone.utc).isoformat(), selected=selected, decisions=decisions,
        contract_sha256=file_hash(args.output/'contract.json'),
        validation_inference_sha256=file_hash(args.output/'validation/inference.csv'),
        test_outcomes_consumed=False, denominator=config['primary_family']))
    print(json.dumps(dict(stage='screen', selected=selected)), flush=True)

def test(args):
    from factorlab.research.automatic import write_json
    contract, panel = inputs(args.output, data_root=getattr(args, 'data', None),
        terminal_root=getattr(args, 'terminal_funding', None))
    lock = json.loads((args.output/'validation-selection-lock.json').read_text(encoding='utf-8'))
    if lock['contract_sha256'] != file_hash(args.output/'contract.json'):
        raise ValueError('selection lock does not bind this frozen study')
    config = dict(contract['config'])
    config['data_range'] = [config['windows']['research'][0], config['data']['end']]
    scores, _, breadth, _ = make_targets(panel, config)
    targets = {p.stem: pd.read_parquet(p) for p in (args.output/'targets').glob('*.parquet')}
    inference, summary, _ = evaluate_window(args.output, 'test', config, panel, scores, targets, breadth)
    exclusions = []
    for mechanism in config['mechanisms']:
        key, control = mechanism['id'], mechanism['control']
        if not (summary.candidate.eq(key) & summary.case.eq('base')).any():
            exclusions.append(dict(candidate=key, status='SCREEN_REJECTED_NO_CONTRIBUTION_ESTIMATE'))
            continue
        contributions = pd.read_csv(args.output/'test'/(key+'-base-contribution.csv'), index_col=0).sum()
        excluded = contributions.abs().idxmax()
        for identity in (key, control):
            reduced = targets[identity].copy()
            if excluded in reduced.columns:
                reduced[excluded] = 0.
            try:
                daily, _ = frictional_screen(reduced, panel, *config['windows']['test'],
                    fee_rate=config['execution']['fee_rate'], slippage_bps=config['execution']['slippage_bps'])
            except ValueError as exc:
                exclusions.append(dict(candidate=key, evaluated=identity, excluded=excluded, status='REJECTED', reason=str(exc)))
                continue
            daily.to_csv(args.output/'test'/(key+'-exclude-'+excluded+'-'+identity+'.csv'))
            exclusions.append(dict(candidate=key, evaluated=identity, excluded=excluded,
                construction='REMOVE_SLEEVE_NO_REBUDGET_DIAGNOSTIC', **metrics(daily.net_return)))
    pd.DataFrame(exclusions).to_csv(args.output/'test'/'concentration-exclusions.csv', index=False)
    write_json(args.output/'test-reveal.json', dict(revealed_utc=datetime.now(timezone.utc).isoformat(),
        selection_lock_sha256=file_hash(args.output/'validation-selection-lock.json'),
        fresh_independent_oos=False, selected_before_reveal=lock['selected'],
        no_test_reselection=True, independent_confirmation='NOT_AVAILABLE'))
    print(json.dumps(dict(stage='test', candidates=len(config['mechanisms']), selected=lock['selected'])), flush=True)

def account(args):
    from factorlab.research.automatic import write_json
    from factorlab.research.cross_sectional_audit import audit_replay
    from factorlab.research.cross_sectional_economics import save_replay
    from factorlab.research.multi_mechanism_execution import replay
    contract, panel = inputs(args.output, data_root=getattr(args, 'data', None),
        terminal_root=getattr(args, 'terminal_funding', None))
    config = contract['config']
    # Account diagnostics cannot run ahead of the locked test reveal.
    reveal = json.loads((args.output/'test-reveal.json').read_text(encoding='utf-8'))
    start, end = config['windows'][args.window]
    bars, funding, rules, qualification = prepare_execution_panel(panel, start, end)
    symbols = [r['symbol'] for r in qualification if r['status'] == 'CONDITIONAL_EXECUTABLE']
    key = args.candidate
    case = next(c for c in config['cost_cases'] if c['id'] == args.case)
    targets = pd.read_parquet(args.output/'targets'/(key+'.parquet')).reindex(columns=symbols)
    root = args.output/'accounts'/(args.window+'-'+key+'-'+args.case)
    cost, portfolio = config['execution'], config['portfolio']
    result = replay({s: bars[s] for s in symbols}, targets, {s: funding[s] for s in symbols},
        {s: rules[s] for s in symbols}, pd.Timestamp(start), pd.Timestamp(end)-pd.Timedelta(hours=1),
        capital=portfolio['capital_usdt'], fee_rate=cost['fee_rate']*case['fee_multiplier'],
        slippage_bps=cost['slippage_bps']*case['slippage_multiplier'],
        participation=cost['participation']*case['capacity_multiplier'], fill_ratio=case['fill_ratio'],
        delay_bars=case['delay_bars'], allow_short=True, allow_missing=True,
        reserve_policy=dict(trigger=portfolio['reserve_trigger'], restore=portfolio['reserve_restore']))
    save_replay(root, result)
    audit = audit_replay(result, funding, capital=portfolio['capital_usdt'], start=pd.Timestamp(start),
        end=pd.Timestamp(end))
    write_json(root/'audit.json', audit)
    summary = metrics(result['daily']['return'])
    summary.update(selected_finalist=key in reveal['selected_before_reveal'],
        diagnostic_only=key not in reveal['selected_before_reveal'], candidate=key,
        case=args.case, window=args.window)
    write_json(root/'financial.json', summary)
    print(json.dumps(dict(stage='account', output=str(root), **summary)), flush=True)

def export(args):
    """Use the existing factorlab-research cross_sectional_replay batch entry."""
    from factorlab.research.automatic import write_json
    contract, panel = inputs(args.output, data_root=getattr(args, 'data', None),
        terminal_root=getattr(args, 'terminal_funding', None))
    json.loads((args.output/'test-reveal.json').read_text(encoding='utf-8'))
    config = contract['config']
    start, end = config['windows'][args.window]
    bars, funding, rules, qualification = prepare_execution_panel(panel, start, end)
    symbols = [row['symbol'] for row in qualification if row['status'] == 'CONDITIONAL_EXECUTABLE']
    root = args.output/('batch-input-'+args.window+'-'+args.case)
    root.mkdir()
    case = next(c for c in config['cost_cases'] if c['id'] == args.case)
    names = sorted({m['id'] for m in config['mechanisms']} |
                   {m['control'] for m in config['mechanisms']} |
                   {'DYNAMIC_EQUAL_WEIGHT', 'DYNAMIC_INVERSE_VOLATILITY'})
    cost, portfolio = config['execution'], config['portfolio']
    registry_contract = dict(execution=cost, portfolio=dict(
        initial_capital_usdt=portfolio['capital_usdt'],
        reserve_trigger_initial_capital_fraction=portfolio['reserve_trigger'],
        reserve_restore_initial_capital_fraction=portfolio['reserve_restore']))
    tasks = []
    for name in names:
        target = pd.read_parquet(args.output/'targets'/(name+'.parquet')).reindex(columns=symbols)
        target = target.loc[(target.index >= pd.Timestamp(start)-pd.Timedelta(days=3))
                            & (target.index < pd.Timestamp(end))]
        arrays = dict(timestamps=bars[symbols[0]].index.as_unit('ns').asi8,
            target_timestamps=target.index.as_unit('ns').asi8, targets_a=target.to_numpy(dtype=float))
        for symbol in symbols:
            arrays['bars_'+symbol] = bars[symbol].to_numpy(dtype=float)
            events = funding[symbol]
            arrays['funding_'+symbol] = np.column_stack([
                pd.DatetimeIndex(events.timestamp).as_unit('ms').asi8, events.rate, events.mark])
        data = root/(name+'.npz')
        np.savez(data, **arrays)
        definition = dict(status='FROZEN', code_commit=contract['code_commit'],
            data_sha256=file_hash(data), symbols=symbols,
            data_shape=dict(rows=len(arrays['timestamps']), assets=len(symbols)),
            rules={s: rules[s] for s in symbols},
            contract=registry_contract, replays=[dict(id=name, target_key='a', window=[start, end],
                case=case, capture_details=True)])
        write_json(root/(name+'.json'), definition)
        tasks.append(dict(id=name, entry='multi_mechanism',
            parameters=dict(stage='cross_sectional_replay', workers=1),
            inputs=dict(definition=name+'.json', data=name+'.npz'), device='cpu',
            memory_budget_mb=4096, gpu_memory_limit_mb=None, timeout_seconds=14400,
            outputs=['cross-sectional-replays.json', 'captures/0/daily.csv', 'captures/0/fills.csv']))
    write_json(root/'manifest.json', dict(schema_version=1, commit=contract['code_commit'],
        timeout_seconds=57600, budget_cu=0, tasks=tasks))
    print(json.dumps(dict(stage='export', manifest=str(root/'manifest.json'), tasks=len(tasks))), flush=True)

def execute(parameters, inputs, output, *, commit):
    """Run one Alpha stage with explicit file inputs into a new task directory.

    Freeze requires config and data (qualification_manifest.json). Other stages
    require study (contract.json) and data. Optional terminal_funding also names
    its qualification manifest. data_*, terminal_* and study_* declare sibling
    tree files; study files retain their paths relative to contract.json.
    """
    stage = parameters['stage']
    stages = dict(freeze=freeze, screen=screen, test=test, account=account, export=export)
    if stage not in stages:
        raise ValueError('Unknown Alpha workflow stage: '+stage)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError('Alpha stage output must be empty')
    if stage != 'freeze':
        study = Path(inputs['study']).parent
        for name, value in inputs.items():
            if name == 'study' or name.startswith('study_'):
                source = Path(value)
                destination = output/source.relative_to(study)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
    args = SimpleNamespace(output=output, commit=commit,
        config=Path(inputs['config']) if 'config' in inputs else None,
        data=panel_input_root(inputs),
        terminal_funding=panel_input_root(inputs, 'terminal_funding', funding_only=True)
            if 'terminal_funding' in inputs else None,
        candidate=parameters.get('candidate'), case=parameters.get('case', 'base'),
        window=parameters.get('window', 'test'),
        source_names=parameters['source_names'] if stage == 'freeze' else None)
    if args.window not in ('research', 'validation', 'test'):
        raise ValueError('Unknown Alpha study window')
    if stage == 'account' and not args.candidate:
        raise ValueError('Alpha account stage requires candidate')
    stages[stage](args)
    return dict(entry='alpha_discovery', stage=stage)
