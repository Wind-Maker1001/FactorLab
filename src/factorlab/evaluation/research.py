"""Typed research evaluation; no fitting, selection, or execution simulation."""

from __future__ import annotations

from dataclasses import asdict
import math
from typing import Mapping

import numpy as np
import pandas as pd

from factorlab.backtest.fees import FeeSchedule
from factorlab.dataset.identity import frame_hash
from factorlab.metrics.factor import evaluate_factors
from factorlab.metrics.portfolio import calculate_portfolio_metrics
from factorlab.metrics.prediction import evaluate_predictions
from factorlab.metrics.robustness import RobustnessOptions, hac_mean_se, holm_adjust, mean_uncertainty


from factorlab.evaluation.contracts import (
    EVIDENCE, EvaluationContext, EvaluationResult, MetricValue, _dates, _finite, _metric,
)


class ResearchEvaluation:
    """Evaluate completed research artifacts under a caller-declared context."""

    def __init__(self, context: EvaluationContext):
        self.context = context

    def fixed_income(self, name, risk, scenarios):
        """Describe fixed-exposure curve scenarios, never realized account returns."""
        required = ('present_value', 'effective_duration', 'effective_convexity', 'dv01')
        if risk.get('risk_basis') != 'continuous_zero_curve':
            raise ValueError('explicit continuous zero-curve risk basis required')
        for key in required:
            if not math.isfinite(risk[key]):
                raise ValueError('finite fixed-income risk metrics required')
        frame = pd.DataFrame(scenarios)
        if frame.empty or frame['id'].duplicated().any():
            raise ValueError('nonempty unique scenarios required')
        _finite(frame, ['pnl'])
        return EvaluationResult(name, 'fixed_income_scenario', self.context,
            {key: _metric(risk[key]) for key in required}, {'scenarios': frame},
            {'scenarios': frame_hash(frame[['id', 'pnl']])},
            {'currency': risk['currency'], 'cashflow_status': 'SCHEDULED_NOT_OBSERVED',
             'risk_basis': risk['risk_basis'], 'historical_return_evidence': False})

    def _sample(self, frame, keys):
        frame = frame.copy()
        if frame.columns.duplicated().any():
            raise ValueError("duplicate columns")
        frame["date"] = _dates(frame["date"])
        if frame.empty or frame.duplicated(keys).any():
            raise ValueError("nonempty unique sample required")
        if tuple(sorted(frame.date.dt.strftime("%Y-%m-%d").unique())) != self.context.calendar:
            raise ValueError("sample dates must exactly cover the evaluation calendar")
        return frame.sort_values(keys).reset_index(drop=True)

    def predictions(self, name, frame, *, folds, top_k=20, minimum_cross_section=2):
        """Evaluate OOS scores with explicit exclusive train/validation/test bounds.

        ``folds`` requires fold, train_end, validation_start, validation_end,
        test_start and test_end. End bounds are exclusive. Label maturity must
        be proved by label_end on the fold receipt (no later than train_end).
        """
        sample = self._sample(frame, ["date", "symbol"])
        if sample.symbol.isna().any():
            raise ValueError("missing security identity")
        required = {"fold", "train_end", "validation_start", "validation_end", "test_start", "test_end", "label_end"}
        if not required.issubset(folds) or folds.empty or folds.fold.duplicated().any():
            raise ValueError("unique complete fold receipts required")
        if set(sample.fold) != set(folds.fold):
            raise ValueError("prediction and fold identities differ")
        bounds = folds.copy()
        for column in required - {"fold"}:
            bounds[column] = _dates(bounds[column])
        for row in bounds.itertuples():
            if not (row.label_end <= row.train_end <= row.validation_start
                    < row.validation_end <= row.test_start < row.test_end):
                raise ValueError("unsafe train/validation/test boundaries or immature training labels")
            dates = sample.loc[sample.fold.eq(row.fold), "date"]
            if not dates.between(row.test_start, row.test_end, inclusive="left").all():
                raise ValueError("prediction outside its test window")
        result = evaluate_predictions(sample, target_col=self.context.label,
            top_k=top_k, minimum_cross_section=minimum_cross_section, fold_col="fold")
        overall = result.overall.iloc[0]
        metrics = {k: _metric(overall[k]) for k in (
            "prediction_rank_ic_mean", "prediction_rank_icir", "prediction_ic_mean", "prediction_icir")}
        identity = sample[["date", "symbol", "fold", self.context.label]]
        receipts = {"observations": frame_hash(identity), "folds": frame_hash(bounds),
                    "finite_pairs": frame_hash(sample.loc[sample.score.notna() & sample[self.context.label].notna(), ["date", "symbol"]])}
        return EvaluationResult(name, "prediction", self.context, metrics,
            {"daily": result.daily.copy(), "summary": result.summary.copy()}, receipts,
            {"top_k": top_k, "minimum_cross_section": minimum_cross_section})

    def walk_forward(self, name, result, *, folds, top_k=20, minimum_cross_section=2):
        """Adapt a completed WalkForwardResult; never fit or reselect a model.

        Explicit fold receipts are required even for legacy results whose audit
        metadata does not carry a complete dataset or label-maturity identity.
        """
        return self.predictions(name, result.predictions, folds=folds,
            top_k=top_k, minimum_cross_section=minimum_cross_section)

    def ensemble(self, name, result, members, *, labels, folds, top_k=20,
                 minimum_cross_section=2):
        """Diagnose frozen fusion with separate retrospective labels and fold audit."""
        from factorlab.evaluation.ensemble import evaluate_ensemble

        return evaluate_ensemble(self, name, result, members, labels=labels,
            folds=folds, top_k=top_k, minimum_cross_section=minimum_cross_section)

    def factors(self, name, frame, factor_names, *, minimum_cross_section=20, quantiles=5):
        """Evaluate factor diagnostics, not executable returns or fitted models."""
        sample = self._sample(frame, ["date", "symbol"])
        factor_names = list(factor_names)
        result = evaluate_factors(sample, factor_names, target=self.context.label,
            minimum_cross_section=minimum_cross_section, quantiles=quantiles,
            calendar=pd.to_datetime(self.context.calendar))
        metrics = {str(row["scope"]) + ":" + str(row["factor"]) + ":" + key: _metric(row[key])
                   for row in result.summary.to_dict("records")
                   for key in ("IC Mean", "ICIR", "RankIC Mean", "RankICIR")}
        return EvaluationResult(name, "factor", self.context, metrics,
            {key: getattr(result, key).copy() for key in (
                "daily_ic", "summary", "quantile_returns", "autocorrelation", "turnover", "correlation")},
            {"observations": frame_hash(sample[["date", "symbol", self.context.label]]),
             **{"finite_pairs:" + factor: frame_hash(sample.loc[
                 np.isfinite(sample[factor]) & np.isfinite(sample[self.context.label]),
                 ["date", "symbol"]]) for factor in factor_names}},
            {"factors": list(factor_names), "minimum_cross_section": minimum_cross_section,
             "quantiles": quantiles})

    def benchmark(self, name, nav, *, turnover_convention=None):
        """Evaluate benchmark NAV; a convention does not supply missing turnover."""
        return self.portfolio(name, nav, benchmark_only=True,
                              turnover_convention=turnover_convention)

    def portfolio(self, name, nav, *, trades=None, positions=None, benchmark_only=False,
                  turnover_convention=None):
        """Evaluate normalized NAV; supplied turnover needs its explicit convention.

        A turnover column without a convention is retained as source evidence,
        not exposed as a comparable metric. Different conventions remain separate
        comparison groups; conversion must precede evaluation.
        """
        sample = self._sample(nav, ["date"])
        columns = ["strategy_nav", "benchmark_nav", "strategy_return", "benchmark_return"]
        _finite(sample, columns)
        for prefix in ("strategy", "benchmark"):
            returns = sample[prefix + "_return"].to_numpy()
            if (returns <= -1).any() or not np.allclose(
                    np.cumprod(1 + returns), sample[prefix + "_nav"], rtol=1e-9, atol=1e-12):
                raise ValueError("NAV must reconcile to returns from normalized origin 1")
        if benchmark_only and not np.array_equal(sample.strategy_return, sample.benchmark_return):
            raise ValueError("benchmark-only results must use benchmark returns")
        for column in ("transaction_cost", "turnover"):
            if column in sample:
                _finite(sample, [column])
                if (sample[column] < 0).any():
                    raise ValueError(column + " must be nonnegative")
        tables = {"daily": sample.copy()}
        if trades is not None:
            trades = trades.copy()
            _finite(trades, ["trade_notional", "transaction_cost"])
            if (trades[["trade_notional", "transaction_cost"]] < 0).any().any():
                raise ValueError("negative execution receipts")
            dates = _dates(trades.execution_date)
            if not dates.isin(sample.date).all():
                raise ValueError("trade outside evaluation window")
            if "transaction_cost" in sample:
                costs = trades.assign(date=dates).groupby("date").transaction_cost.sum()
                if not np.allclose(costs.reindex(sample.date, fill_value=0), sample.transaction_cost):
                    raise ValueError("trade and NAV costs disagree")
            tables["trades"] = trades
        raw = calculate_portfolio_metrics(sample, trades, positions,
            self.context.periods_per_year, self.context.risk_free_rate)
        metrics = {k: _metric(v) for k, v in raw.items()}
        for metric, column in (("total_transaction_cost", "transaction_cost"),
                               ("portfolio_turnover", "turnover")):
            if column not in sample:
                metrics[metric] = MetricValue(None, "NOT_COMPUTABLE", "missing " + column + " receipt")
        if "turnover" in sample and not turnover_convention:
            metrics["portfolio_turnover"] = MetricValue(
                None, "NOT_COMPUTABLE", "missing turnover convention")
        if trades is None:
            metrics["number_of_trades"] = MetricValue(None, "NOT_COMPUTABLE", "missing trade ledger")
        if "holdings" not in sample and positions is None:
            metrics["average_holdings"] = MetricValue(None, "NOT_COMPUTABLE", "missing positions")
        receipts = {"benchmark": frame_hash(sample[["date", "benchmark_return", "benchmark_nav"]])}
        return EvaluationResult(name, "benchmark" if benchmark_only else "portfolio",
            self.context, metrics, tables, receipts,
            {"metric_conventions": {
                "portfolio_turnover": turnover_convention,
                "maximum_drawdown": "SIGNED_NAV_OVER_RUNNING_PEAK_MINUS_ONE",
                "sharpe_ratio": "SAMPLE_STD_DDOF1_ANNUALIZED_ZERO_OR_DECLARED_CASH_HURDLE",
            }})

    def overfitting(self, name, returns, *, search, partitions=8, batch_size=128,
                    benchmark_sharpe=0.0, confidence=0.95):
        """Diagnose a declared search family without changing selection or admission."""
        from factorlab.evaluation.overfitting import evaluate_overfitting

        return evaluate_overfitting(self, name, returns, search=search,
            partitions=partitions, batch_size=batch_size,
            benchmark_sharpe=benchmark_sharpe, confidence=confidence)

    def ablation(self, name, daily):
        """Recompute existing receipt-based descriptive factorial comparisons."""
        from factorlab.validation.ablation_statistics import summarize_ablation

        sample = self._sample(daily, ["model", "group", "fold", "date"])
        metrics, contrasts, volatility = summarize_ablation(sample)
        return EvaluationResult(name, "ablation", self.context, {},
            {"daily": sample, "summary": metrics, "contrasts": contrasts, "volatility": volatility},
            {"daily": frame_hash(sample)}, {"inference": "descriptive_only"})


def _compatible(left, right):
    layers = {"benchmark": "portfolio"}
    if (left.context != right.context
            or layers.get(left.kind, left.kind) != layers.get(right.kind, right.kind)):
        raise ValueError("incompatible research context or result layer")
    if left.receipts != right.receipts or left.metadata != right.metadata:
        raise ValueError("sample, benchmark, folds or evaluation settings differ")


def compare_results(results):
    """Compare strictly identical estimands without ranking or selecting a winner."""
    results = list(results)
    if len(results) < 2 or len({r.name for r in results}) != len(results):
        raise ValueError("at least two uniquely named results required")
    for result in results[1:]:
        _compatible(results[0], result)
    return pd.DataFrame([{"name": r.name, "metric": k, **asdict(v)}
                         for r in results for k, v in r.metrics.items()])


def paired_inference(results, *, baseline, metric, options: RobustnessOptions):
    """Two-sided HAC/block-bootstrap inference on predeclared daily contrasts.

    Holm's family is every supplied non-baseline arm, including unavailable
    tests. No stock-day pooling or fold-level independence assumption is used.
    """
    results = list(results)
    compare_results(results)
    by_name = {r.name: r for r in results}
    reference = by_name[baseline]
    if reference.kind not in {"prediction", "portfolio", "benchmark"}:
        raise ValueError("paired inference requires prediction or portfolio daily metrics")
    allowed = ({"prediction_rank_ic", "prediction_ic", "top_bottom_spread"}
               if reference.kind == "prediction" else {"strategy_return"})
    if metric not in allowed or options.holding_days != reference.context.holding_days:
        raise ValueError("metric or inference holding horizon mismatch")
    calendar = pd.to_datetime(reference.context.calendar)
    def values(result):
        daily = result.tables["daily"]
        if daily.date.duplicated().any():
            raise ValueError("one observation per trading day required")
        return daily.set_index("date")[metric].reindex(calendar).to_numpy(dtype=float)
    base = values(reference)
    rows = []
    for result in results:
        if result.name == baseline:
            continue
        row = mean_uncertainty(values(result) - base, signal_dates=len(calendar),
            options=options, identity=baseline + ":" + result.name + ":" + metric)
        rows.append({"name": result.name, "baseline": baseline, "metric": metric,
                     "null_hypothesis": "mean paired daily difference = 0", **row})
    adjusted = holm_adjust([r["hac_p_value"] for r in rows], family_size=len(rows))
    for row, p in zip(rows, adjusted):
        row.update(holm_p_value=p, family_size=len(rows), unit="market_trading_day",
                   confidence_level=options.confidence_level,
                   bootstrap_block_days=options.bootstrap_block_days,
                   hac_lags=options.hac_lags, bootstrap_repetitions=options.bootstrap_repetitions,
                   random_seed=options.random_seed, min_valid_days=options.min_valid_days,
                   min_coverage=options.min_coverage, holding_days=options.holding_days,
                   adjustment="holm_fixed_family", alternative="two_sided",
                   bootstrap="non_circular_overlapping_moving_blocks_percentile",
                   start=calendar[0], end=calendar[-1])
    return pd.DataFrame(rows)


def reprice_costs(trades, scenarios: Mapping[str, FeeSchedule]):
    """Reprice actual fills only; returns cost receipts, never scenario NAV.

    Slippage is the fee schedule's explicit additive cost component. Recorded
    fills stay fixed, so changed cash feasibility or rejected orders are not
    simulated. Execution-constraint comparisons require separate actual runs.
    """
    required = {"execution_date", "side", "trade_notional", "transaction_cost", "executed_shares", "execution_price"}
    if not required.issubset(trades):
        raise ValueError("complete actual-fill ledger required")
    _finite(trades, list(required - {"execution_date", "side"}))
    dates = _dates(trades.execution_date)
    if not trades.side.isin(["BUY", "SELL", "buy", "sell"]).all():
        raise ValueError("side must be buy or sell")
    if (trades[["trade_notional", "transaction_cost", "executed_shares", "execution_price"]] < 0).any().any():
        raise ValueError("negative fill ledger values")
    if not np.allclose(trades.trade_notional, trades.executed_shares * trades.execution_price):
        raise ValueError("fill notional mismatch")
    if not scenarios:
        raise ValueError("explicit named cost scenarios required")
    rows = []
    for name, schedule in scenarios.items():
        for position, (row, day) in enumerate(zip(trades.itertuples(), dates)):
            fee = schedule.calculate(day, row.side, row.trade_notional)
            rows.append({"scenario": name, "fill": position, "execution_date": day,
                "scope": "FIXED_ACTUAL_FILLS_COST_ONLY", "recorded_cost": row.transaction_cost,
                "cost_delta": fee.total - row.transaction_cost, **fee.to_dict()})
    return pd.DataFrame(rows, columns=["scenario", "fill", "execution_date", "scope", "recorded_cost",
        "cost_delta", "commission", "stamp_duty", "transfer_fee", "side_fee", "slippage", "transaction_cost"])


KEYS = ["date", "symbol"]


def common_predictions(parts, *, target):
    baseline = None
    for key, part in parts.items():
        local = part.sort_values(['fold', *KEYS]).reset_index(drop=True)
        if not np.isfinite(local.score).all():
            raise ValueError('nonfinite model prediction: ' + key)
        identity = frame_hash(local[['fold', *KEYS, target]])
        if baseline is not None and baseline != identity:
            raise ValueError('models must use identical test keys and labels')
        baseline = identity
    return baseline


def daily_metrics(predictions, top_k, minimum_cross_section, *, target):
    rows = []
    for (model, fold, day), part in predictions.groupby(['model_id', 'fold', 'signal_date'], sort=True):
        n = len(part)
        ic = part.prediction.corr(part[target], method='spearman') if n >= minimum_cross_section else np.nan
        order = part.sort_values(['prediction', 'symbol'], kind='stable')
        k = min(top_k, n // 2)
        spread = order[target].iloc[-k:].mean() - order[target].iloc[:k].mean() if k else np.nan
        rows.append(dict(model_id=model, fold=fold, date=day, year=pd.Timestamp(day).year, rank_ic=ic, top_bottom_raw_price_change=spread, observations=n))
    return pd.DataFrame(rows)


def summarize_daily(daily, groups):
    """Summarize complete supplied trading slots, with NaN for missing IC.

    Dates absent from the input are not inferred. Each fold is independent;
    within a summary group there must be one row per fold/date slot.
    """
    rows = []
    for keys, part in daily.groupby(groups, sort=True):
        keys = keys if isinstance(keys, tuple) else (keys,)
        part = part.sort_values(['fold', 'date'])
        if part.duplicated(['fold', 'date']).any():
            raise ValueError('summary requires unique fold/date slots within each group')
        valid = part.rank_ic.dropna()
        sd = valid.std(ddof=1)
        rows.append(dict(zip(groups, keys), rank_ic=float(valid.mean()),
            icir=float(valid.mean() / sd) if sd > 0 else None,
            positive_date_ratio=float(valid.gt(0).mean()), effective_cross_sections=len(valid),
            security_days=int(part.observations.sum()), missing_rank_ic_dates=int(part.rank_ic.isna().sum()),
            top_bottom_raw_price_change=float(part.top_bottom_raw_price_change.mean()),
            hac20_se=hac_mean_se(part.rank_ic, segments=part.fold)))
    return pd.DataFrame(rows)


def paired_daily(daily):
    """Paired IC differences on the supplied union of fold/date trading slots.

    Only jointly observed values contribute; other slots remain NaN. Supply
    rows for every scheduled trading slot, including dates missing both models.
    Folds are independent segments, not a single joined observation sequence.
    """
    from itertools import combinations
    rows = []
    wide = daily.pivot(index=['fold', 'date'], columns='model_id', values='rank_ic').sort_index()
    for left, right in combinations(wide.columns, 2):
        delta = wide[left] - wide[right]
        valid = delta.dropna()
        rows.append(dict(left=left, right=right, paired_dates=len(valid),
            mean_rank_ic_difference=float(valid.mean()),
            hac20_se=hac_mean_se(delta, segments=wide.index.get_level_values('fold')),
            positive_difference_ratio=float(valid.gt(0).mean())))
    return pd.DataFrame(rows)


def verify_predictions(path, *, expected_sha256, expected_models, rows_per_model,
                       sessions_per_model, folds, target, common_test_hash):
    """Bind prediction bytes, model coverage and test identities before execution."""
    from factorlab.dataset.identity import file_hash

    if file_hash(path) != expected_sha256:
        raise ValueError('PREDICTION_SHA256_DRIFT')
    predictions = pd.read_parquet(path)
    if (len(predictions) != rows_per_model * len(expected_models)
            or set(predictions.model_id) != set(expected_models)):
        raise ValueError('PREDICTION_IDENTITY_MISMATCH')
    for _, part in predictions.groupby('model_id'):
        if (len(part) != rows_per_model or part.signal_date.nunique() != sessions_per_model
                or set(part.fold) != set(folds)):
            raise ValueError('FOLD_IDENTITY_MISMATCH')
        sample = part.rename(columns={'signal_date': 'date'})[['fold', *KEYS, target]]
        if frame_hash(sample) != common_test_hash:
            raise ValueError('COMMON_TEST_MISMATCH')
    return predictions


def compare_reconstruction(original, rebuilt):
    old = original.rename(columns={'signal_date': 'date', 'prediction': 'score'})
    merged = old[['fold', *KEYS, 'score']].merge(rebuilt[['fold', *KEYS, 'score']],
        on=['fold', *KEYS], how='outer', validate='one_to_one', suffixes=('_old', '_new'), indicator=True)
    if not merged._merge.eq('both').all():
        raise ValueError('RECONSTRUCTION_TEST_KEYS_MISMATCH')
    rows = []
    for fold, part in merged.groupby('fold'):
        delta = np.abs(part.score_old - part.score_new)
        matched = np.allclose(part.score_old, part.score_new, rtol=1e-10, atol=1e-12)
        rows.append(dict(fold=int(fold), rows=len(part), maximum_absolute_difference=float(delta.max()), matched=bool(matched)))
    if not all(row['matched'] for row in rows):
        raise ValueError('RECONSTRUCTION_PREDICTION_MISMATCH: ' + str(rows))
    return rows


def make_targets(scores, calendar, symbols, config, scheme, *, holding_sessions):
    """Anchor to Test session zero; only open positions with a full in-Test horizon."""
    import hashlib
    from factorlab.portfolio.topk import select_top_k
    dates = pd.DatetimeIndex(calendar)
    rows, decisions = [], []
    for position in range(0, len(dates) - 1, config['rebalance_sessions']):
        day = dates[position]
        part = scores.loc[scores.date.eq(day), ['date', 'symbol', 'score']].copy()
        reason = 'RANKED'
        if position + holding_sessions + 1 >= len(dates):
            selected = set()
            reason = 'TERMINAL_ZERO_TARGET'
        elif len(part) < config['minimum_cross_section']:
            selected = set()
            reason = 'MISSING_OR_SPARSE_SIGNAL_CASH'
        else:
            if scheme == 'hash_equal':
                part['hash'] = part.symbol.map(lambda s: hashlib.sha256(s.encode()).hexdigest())
                part = part.sort_values(['hash', 'symbol'])
                part['score'] = np.arange(len(part), 0, -1, dtype=float)
            selected = set(select_top_k(part, top_k=config['top_k'],
                minimum_cross_section=config['minimum_cross_section']).symbol)
        rows.extend(dict(date=day, symbol=symbol, target_weight=config['target_weight'] if symbol in selected else 0.)
            for symbol in sorted(symbols))
        decisions.append(dict(date=day, reason=reason, candidates=len(part), selected=len(selected)))
    return pd.DataFrame(rows), pd.DataFrame(decisions)


def execution_bars(bars):
    data = bars.copy()
    data['trade_status'] = data.suspended.map({0: 1, 1: 0})
    data['is_st'] = data.st_status.where(data.st_status.isin([0, 1]))
    return data


def valuation_gaps(result, bars):
    """Identify actual held-security missing closes, not future candidate exclusions."""
    marks = result.positions.merge(bars[KEYS + ['raw_close']], on=KEYS, how='left', validate='one_to_one')
    bad = ~np.isfinite(marks.raw_close) | marks.raw_close.le(0)
    return marks.loc[bad, KEYS + ['shares', 'mark_price', 'raw_close']].copy()


def execute(scores, bars, dates, symbols, config, scheme, output, *, dataset_id,
            holding_sessions, universe_id, source_kind, valuation_qualifier=None, target_plan=None):
    from datetime import date
    from factorlab.backtest.execution import AShareExecutionBacktester, ExecutionBacktestConfig
    from factorlab.backtest.fees import FeeRule, FeeSchedule
    from factorlab.strategies.real_shared_portfolio import audit_ledger
    from factorlab.errors import SchemaError
    import json
    output.mkdir()
    targets, decisions = (make_targets(scores, dates, symbols, config, scheme, holding_sessions=holding_sessions)
        if target_plan is None else target_plan)
    targets.to_parquet(output / 'targets.parquet', index=False)
    decisions.to_csv(output / 'decisions.csv', index=False)
    engine = AShareExecutionBacktester(ExecutionBacktestConfig(initial_cash=config['initial_cash'],
        benchmark_open_price_column='raw_open', benchmark_close_price_column='raw_close'),
        FeeSchedule([FeeRule(effective_from=date(1990, 1, 1), **config['fees'])]))
    # An explicitly modelled zero-interest cash comparator supplies source sessions;
    # it is not a manufactured security or a market-index return series.
    reference = pd.DataFrame(dict(date=dates, raw_open=1., raw_close=1.))
    result = engine.run_target_weights(targets, bars.loc[bars.date.isin(dates)], reference)
    for name in ('trades', 'positions', 'nav', 'rejections', 'target_comparison'):
        getattr(result, name).to_parquet(output / (name + '.parquet'), index=False)
    gaps = valuation_gaps(result, bars)
    gaps.to_csv(output / 'valuation-gaps.csv', index=False)
    qualifications = None
    if valuation_qualifier is not None:
        qualifications = valuation_qualifier(result, bars)
        qualifications.to_parquet(output / 'valuation-qualifications.parquet', index=False)
    if len(gaps) and qualifications is None:
        return result, dict(status='PARTIAL', reason='UNOBSERVED_HELD_CLOSE',
            first_unreliable_date=str(gaps.date.min().date()), affected_security_days=len(gaps),
            total_return_status='TOTAL_RETURN_UNAVAILABLE', total_return=None), None
    audit = audit_ledger(result, bars.loc[bars.date.isin(dates)], config['initial_cash'],
        valuation_prices=qualifications)
    nav = result.nav.set_index('date').reindex(dates)
    if not nav.index[nav.strategy_nav.isna()].equals(dates[:1]):
        raise SchemaError('missing execution sessions other than initial cash day')
    nav.loc[dates[0], ['strategy_nav', 'portfolio_value', 'cash', 'holdings', 'transaction_cost',
        'turnover', 'buy_notional', 'sell_notional', 'executed_orders']] = [1., config['initial_cash'], config['initial_cash'], 0, 0., 0., 0., 0., 0]
    nav['strategy_return'] = nav.strategy_nav.pct_change(fill_method=None).fillna(0.)
    nav['benchmark_nav'], nav['benchmark_return'], nav['excess_nav'] = 1., 0., nav.strategy_nav
    nav['exposure'] = 1 - nav.cash / nav.portfolio_value
    nav = nav.rename_axis('date').reset_index()
    context = EvaluationContext(dataset_id=dataset_id, universe_id=universe_id,
        label=config['return_basis'], label_id='RAW_PRICE', benchmark_id='MODEL_CASH_ZERO_RETURN_NOT_INDEX',
        calendar=tuple(dates.strftime('%Y-%m-%d')), holding_days=holding_sessions, source_kind=source_kind)
    evaluation = ResearchEvaluation(context).portfolio(scheme, nav, trades=result.trades, positions=result.positions)
    metrics = {name:metric.value for name,metric in evaluation.metrics.items()}
    metrics.update(average_exposure=float(nav.exposure.mean()), rejection_count=len(result.rejections),
        rejection_reasons=result.rejections.reason.value_counts().to_dict(),
        mean_absolute_target_deviation=float(result.target_comparison.weight_deviation.abs().mean()),
        maximum_absolute_target_deviation=float(result.target_comparison.weight_deviation.abs().max()),
        fees={name:float(result.trades[name].sum()) for name in ('commission','stamp_duty','transfer_fee','side_fee','slippage','transaction_cost')},
        market_index_status='UNAVAILABLE', total_return_status='TOTAL_RETURN_UNAVAILABLE', total_return=None)
    nav.to_csv(output / 'daily-nav.csv', index=False)
    fees = metrics['fees']
    minimum_impact = (result.trades.commission - result.trades.trade_notional * config['fees']['commission_bps'] / 10000).clip(lower=0).sum()
    partial = result.rejections.merge(result.trades[['signal_date', 'execution_date', 'symbol', 'side']],
        on=['signal_date', 'execution_date', 'symbol', 'side'], how='inner')
    terminal = result.positions.loc[result.positions.date.eq(dates[-1])]
    metrics.update(status='COMPLETED', ledger=audit,
        average_holdings=float(nav.holdings.mean()), minimum_commission_increment=float(minimum_impact),
        partial_fill_records=len(partial), cost_over_initial_cash=fees['transaction_cost']/config['initial_cash'],
        same_fill_gross_price_pnl=float(nav.portfolio_value.iloc[-1] - config['initial_cash'] + fees['transaction_cost']),
        same_fill_gross_price_return=float(nav.strategy_nav.iloc[-1] - 1 + fees['transaction_cost']/config['initial_cash']),
        terminal_holdings=len(terminal), terminal_market_value=float(terminal.market_value.sum()),
        valuation_status='OBSERVED_RAW_CLOSE', trades_count=len(result.trades),
        target_positive_mean_absolute_deviation=float(result.target_comparison.loc[result.target_comparison.target_weight.gt(0), 'weight_deviation'].abs().mean()))
    if qualifications is not None:
        assumed = qualifications.valuation_assumption_used
        metrics.update(valuation_status=('CONDITIONAL_ON_CONFIRMED_SUSPENSION_CARRY'
                if assumed.any() else 'OBSERVED_RAW_CLOSE'),
            valuation_policy=config['valuation_policy'],
            valuation_assumption_security_days=int(assumed.sum()),
            valuation_assumption_account_days=int(qualifications.loc[assumed, 'date'].nunique()),
            valuation_assumption_position_fraction=float(assumed.mean()) if len(assumed) else 0.,
            valuation_assumption_mean_equity_fraction=float(qualifications.loc[assumed].groupby('date')
                .affected_portfolio_weight.sum().reindex(dates, fill_value=0).mean()),
            valuation_assumption_max_equity_fraction=float(qualifications.loc[assumed].groupby('date')
                .affected_portfolio_weight.sum().max()) if assumed.any() else 0.,
            suspended_holding_days=int(qualifications.confirmed_suspended.sum()))
        nav['valuation_status'] = metrics['valuation_status']
        nav.to_csv(output / 'daily-nav.csv', index=False)
    (output / 'metrics.json').write_text(json.dumps(metrics, default=str), encoding='utf-8')
    return result, metrics, nav


def verify_execution_evidence(config, identity, reconstruction, prediction_path, *, folds, completed, accounts=()):
    """Verify saved inference receipts and full-account completion claims."""
    from factorlab.dataset.identity import json_hash, file_hash
    if json_hash(config) != identity['config_hash']:
        raise ValueError('execution configuration identity drift')
    if file_hash(prediction_path) != identity['candidate_prediction_sha256']:
        raise ValueError('candidate prediction identity drift')
    expected = {(model, fold) for model in config['models'] for fold in folds}
    if ({(row['model_id'], row['fold']) for row in reconstruction} != expected
            or not all(row['matched'] for row in reconstruction)):
        raise ValueError('incomplete model reconstruction evidence')
    if completed:
        stock_accounts = {(model, fold) for model in config['models'] + config['benchmarks']
                          if model != 'cash' for fold in folds}
        if ({(row['model_id'], row['fold']) for row in accounts
                if row['model_id'] != 'cash' and row['metrics']['status'] == 'COMPLETED'} != stock_accounts
                or any(row['metrics']['status'] != 'COMPLETED' for row in accounts if row['model_id'] != 'cash')):
            raise ValueError('completed status requires all predeclared stock accounts')
