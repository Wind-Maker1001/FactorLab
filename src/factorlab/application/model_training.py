"""Walk-forward training and historical backtest/report orchestration."""

from dataclasses import asdict
import json
import math
from typing import Any, Dict, Optional
import pandas as pd
import factorlab.backtest as backtest_api
import factorlab.config as config_api
import factorlab.data as data_api
import factorlab.dataset.identity as dataset_identity_api
import factorlab.errors as errors_api
import factorlab.metrics as metrics_api
import factorlab.reports as reports_api
import factorlab.reproducibility as reproducibility_api
import factorlab.universe.csi500 as universe_csi500_api
import factorlab.universe.status as universe_status_api
import factorlab.validation as validation_api
import factorlab.validation.walk_forward as validation_walk_forward_api
from factorlab.application import artifacts, dataset_workflow, market_inputs
import logging

LOGGER = logging.getLogger("factorlab")


def _walk_forward_splitter(config: config_api.ResearchConfig) -> validation_api.ExpandingWalkForwardSplitter:
    values = config.validation
    return validation_api.ExpandingWalkForwardSplitter(
        initial_train_months=values.initial_train_months,
        validation_months=values.validation_months,
        test_months=values.test_months,
        step_months=values.step_months,
        purge_days=values.purge_days,
        embargo_days=values.embargo_days,
    )


def _model_hyperparameters(config: config_api.ResearchConfig, model_name: str) -> Dict[str, Any]:
    if model_name == "factor_score":
        return {
            "weights": dict(config.models.factor_score.weights),
            "normalize_by_absolute_weight": (
                config.models.factor_score.normalize_by_absolute_weight
            ),
        }
    if model_name == "ridge":
        return {
            "alphas": list(config.models.ridge.alphas),
            "fit_intercept": config.models.ridge.fit_intercept,
            "max_iter": config.models.ridge.max_iter,
            "tolerance": config.models.ridge.tolerance,
        }
    if model_name == "lightgbm":
        return {
            "candidates": [
                asdict(candidate) for candidate in config.models.lightgbm.candidates
            ],
            "n_jobs": config.models.lightgbm.n_jobs,
        }
    if model_name == "xgboost":
        return {
            "candidates": [
                asdict(candidate) for candidate in config.models.xgboost.candidates
            ],
            "n_jobs": config.models.xgboost.n_jobs,
        }
    raise errors_api.FactorLabError("Unsupported model: %s" % model_name)


def _json_metrics(values: Dict[str, float]) -> Dict[str, Optional[float]]:
    result: Dict[str, Optional[float]] = {}
    for name, value in values.items():
        numeric = float(value)
        result[name] = numeric if math.isfinite(numeric) else None
    return result


def _backtest_window(
    predictions: pd.DataFrame,
    bars: pd.DataFrame,
    benchmark: pd.DataFrame,
) -> tuple:
    start = pd.Timestamp(predictions["date"].min()).normalize()
    if "exit_date" not in predictions or predictions["exit_date"].dropna().empty:
        raise errors_api.FactorLabError(
            "Out-of-sample predictions require exit_date for backtest horizon audit"
        )
    end = pd.to_datetime(predictions["exit_date"], errors="raise").max().normalize()
    benchmark_dates = pd.to_datetime(benchmark["date"], errors="raise").dt.normalize()
    selected_benchmark = benchmark.loc[benchmark_dates.between(start, end)].copy()
    bar_dates = pd.to_datetime(bars["date"], errors="raise").dt.normalize()
    selected_bars = bars.loc[bar_dates.between(start, end)].copy()
    if selected_benchmark.empty or selected_bars.empty:
        raise errors_api.FactorLabError("Backtest price window is empty")
    return selected_bars, selected_benchmark


def _attach_execution_status(
    config: config_api.ResearchConfig,
    bars: pd.DataFrame,
    full_calendar: pd.DatetimeIndex,
    research_calendar: pd.DatetimeIndex,
    *,
    expected_security_data_version: str,
    expected_security_manifest_sha256: str,
) -> pd.DataFrame:
    """Join one previously audited status generation to cached price rows.

    Status is mandatory for point-in-time membership keys, not for every
    historical price row.  Missing values can therefore remain on warm-up,
    pre-entry, or post-exit bars.  The execution engine fails fast if an
    actual order reaches one of those unaudited rows.
    """

    required_status = {"date", "symbol", "trade_status", "is_st"}
    membership = market_inputs._load_verified_membership(config, research_calendar)
    universe_version = universe_csi500_api.dataframe_sha256(membership)
    status, _, security_manifest = universe_status_api.load_verified_security_data(
        config.paths.universe_dir,
        calendar=full_calendar,
        membership=membership,
        universe_sha256=universe_version,
        expected_provider=config.universe.status_provider,
    )
    actual_manifest_sha256 = artifacts._security_manifest_sha256(security_manifest)
    if (
        security_manifest["security_data_version"]
        != expected_security_data_version
        or actual_manifest_sha256 != expected_security_manifest_sha256
    ):
        raise errors_api.FactorLabError(
            "Security data changed after dataset verification; restart the run"
        )
    status = status.loc[:, sorted(required_status)].copy()
    price_data = bars.drop(
        columns=[name for name in ("trade_status", "is_st") if name in bars],
        errors="ignore",
    ).copy()
    price_data["date"] = pd.to_datetime(
        price_data["date"], errors="raise"
    ).dt.normalize()
    joined = price_data.merge(
        status,
        on=["date", "symbol"],
        how="left",
        validate="one_to_one",
    )
    return (
        joined.sort_values(["date", "symbol"], kind="mergesort")
        .reset_index(drop=True)
    )


def _bind_diagnostic_sources(
    config: config_api.ResearchConfig,
    runner: validation_api.WalkForwardRunner,
    result: validation_walk_forward_api.WalkForwardResult,
    dataset: pd.DataFrame,
    calendar: pd.DatetimeIndex,
) -> None:
    """Rebuild audited stage cohorts from the same verified in-memory input.

    This only repeats deterministic validation/splitting and hashes features,
    labels and keys. No model is fitted, selected or predicted here.
    """
    from factorlab.reports.model import ModelReportError, validate_stage_diagnostics

    try:
        tables = validate_stage_diagnostics(result)
    except ModelReportError as exc:
        raise errors_api.FactorLabError("Invalid stage diagnostics: %s" % exc) from exc
    if not tables:
        raise errors_api.FactorLabError("Formal walk-forward requires complete stage diagnostics")
    prepared = runner._validate_data(dataset)
    folds = list(runner.splitter.split(prepared, calendar=calendar))
    audit = tables["stage_prediction_audit"]
    if set(audit["fold"]) != {fold.fold for fold in folds}:
        raise errors_api.FactorLabError("Stage diagnostic folds differ from verified dataset splitting")
    for fold in folds:
        train = prepared.iloc[fold.train_indices]
        fitted = runner._diagnostic_source_frame(
            train.loc[train[dataset_workflow._target_column(config)].notna()],
            entry_date_col="entry_date", exit_date_col="exit_date",
        )
        fitted_keys = validation_walk_forward_api.diagnostic_frame_sha256(fitted[["date", "symbol"]])
        fitted_sha = validation_walk_forward_api.diagnostic_frame_sha256(fitted)
        for stage, indices in (
            ("TRAIN_IN_SAMPLE", fold.train_indices),
            ("VALIDATION_SELECTION", fold.validation_indices),
            ("HISTORICAL_TEST", fold.test_indices),
        ):
            row = audit.loc[audit["fold"].eq(fold.fold) & audit["stage"].eq(stage)].iloc[0]
            source = runner._diagnostic_source_frame(
                prepared.iloc[indices], entry_date_col="entry_date", exit_date_col="exit_date",
            )
            expected = {
                "source_keys_sha256": validation_walk_forward_api.diagnostic_frame_sha256(source[["date", "symbol"]]),
                "source_sha256": validation_walk_forward_api.diagnostic_frame_sha256(source),
                "fit_source_keys_sha256": fitted_keys,
                "fit_source_sha256": fitted_sha,
                "rows": len(source), "model_name": runner.model_name,
                "target_column": dataset_workflow._target_column(config),
                "top_k": config.portfolio.top_k,
                "minimum_cross_section": config.evaluation.min_cross_section,
                "random_seed": config.seed,
                "selection_metric": runner.selection_metric,
            }
            if any(row[name] != value for name, value in expected.items()):
                raise errors_api.FactorLabError("Stage diagnostic source/config differs from verified dataset: fold %s/%s" % (fold.fold, stage))
            if json.loads(row["feature_names"]) != list(config.factors):
                raise errors_api.FactorLabError("Stage diagnostic features differ from config")


def command_walk_forward(
    config: config_api.ResearchConfig,
    run: reproducibility_api.RunManifest,
    model_name: str,
) -> None:
    """Run one leakage-audited model and both out-of-sample backtests."""

    benchmark = market_inputs._load_benchmark_with_warmup(config)
    full_calendar = data_api.TradingCalendar.from_benchmark_bars(benchmark).dates
    research_calendar = market_inputs._research_calendar(config, full_calendar)
    membership = market_inputs._load_verified_membership(config, research_calendar)
    bar_inputs = market_inputs._load_bar_inputs(config, membership)
    benchmark, pinned_stock_bars, _, _ = bar_inputs
    dataset, dataset_sha256, universe_version = dataset_workflow._load_verified_dataset(
        config, research_calendar, run, full_calendar=full_calendar,
        bar_inputs=bar_inputs,
        require_execution=True,
    )
    pinned_calendar = market_inputs._research_calendar(
        config, data_api.TradingCalendar.from_benchmark_bars(benchmark).dates,
    )
    if not research_calendar.equals(pinned_calendar):
        raise errors_api.FactorLabError("Benchmark calendar changed between verified input snapshots")
    output_dir = config.paths.model_results_dir / model_name / run.run_id
    model_dir = output_dir / "fold_models"

    runner_options: Dict[str, Any] = {
        "model_name": model_name,
        "feature_names": config.factors,
        "target_col": dataset_workflow._target_column(config),
        "top_k": config.portfolio.top_k,
        "minimum_cross_section": config.evaluation.min_cross_section,
        "random_seed": config.seed,
        "model_directory": model_dir,
        "regime_col": (
            "MARKET_REGIME" if config.market_regime.enabled else None
        ),
    }
    if model_name == "factor_score":
        weights = config.models.factor_score.weights
        if not weights:
            raise errors_api.FactorLabError(
                "models.factor_score.weights are required for factor_score"
            )
        runner_options.update(
            factor_weights=weights,
            normalize_by_absolute_weight=(
                config.models.factor_score.normalize_by_absolute_weight
            ),
        )
    elif model_name == "ridge":
        runner_options.update(
            ridge_alphas=config.models.ridge.alphas,
            ridge_fit_intercept=config.models.ridge.fit_intercept,
            ridge_max_iter=config.models.ridge.max_iter,
            ridge_tolerance=config.models.ridge.tolerance,
        )
    elif model_name == "lightgbm":
        runner_options.update(
            lightgbm_candidates=tuple(
                asdict(candidate)
                for candidate in config.models.lightgbm.candidates
            ),
            lightgbm_n_jobs=config.models.lightgbm.n_jobs,
        )
    elif model_name == "xgboost":
        runner_options.update(
            xgboost_candidates=tuple(
                asdict(candidate)
                for candidate in config.models.xgboost.candidates
            ),
            xgboost_n_jobs=config.models.xgboost.n_jobs,
        )
    else:
        raise errors_api.FactorLabError("Unsupported model: %s" % model_name)

    if model_name in {"lightgbm", "xgboost"}:
        runner_options["compute"] = config.compute
    runner = validation_api.WalkForwardRunner(
        _walk_forward_splitter(config), **runner_options
    )
    walk_forward = runner.run(dataset, calendar=research_calendar)
    _bind_diagnostic_sources(config, runner, walk_forward, dataset, research_calendar)
    prediction = metrics_api.evaluate_predictions(
        walk_forward.predictions,
        target_col=dataset_workflow._target_column(config),
        top_k=config.portfolio.top_k,
        minimum_cross_section=config.evaluation.min_cross_section,
        fold_col="fold",
        regime_col=("MARKET_REGIME" if config.market_regime.enabled else None),
    )
    overall = prediction.overall
    if overall.empty or int(overall.iloc[0]["rank_ic_valid_dates"]) == 0:
        raise errors_api.FactorLabError("Walk-forward produced no valid out-of-sample RankIC")

    symbols = walk_forward.predictions["symbol"].drop_duplicates().sort_values()
    bars = pinned_stock_bars.loc[pinned_stock_bars["symbol"].isin(symbols)].copy()
    bars, backtest_benchmark = _backtest_window(
        walk_forward.predictions, bars, benchmark
    )
    backtest_stock_bars_sha256 = universe_csi500_api.dataframe_sha256(bars)
    backtest_benchmark_sha256 = universe_csi500_api.dataframe_sha256(backtest_benchmark)
    backtest = backtest_api.run_fast_backtest(
        walk_forward.predictions[["date", "symbol", "score"]],
        bars,
        backtest_benchmark,
        config=backtest_api.FastBacktestConfig(
            top_k=config.portfolio.top_k,
            rebalance_days=config.portfolio.rebalance_days,
            minimum_cross_section=config.evaluation.min_cross_section,
            initial_cash=config.backtest.initial_cash,
            price_column="adj_open",
            benchmark_price_column="adj_open",
        ),
        fee_schedule=backtest_api.FeeSchedule.from_config(config.fees),
    )
    portfolio_metrics = metrics_api.calculate_portfolio_metrics(
        backtest.nav,
        backtest.trades,
        backtest.positions,
        periods_per_year=config.backtest.annualization_days,
        risk_free_rate=config.backtest.risk_free_rate,
    )
    execution_bars = _attach_execution_status(
        config,
        bars,
        full_calendar,
        research_calendar,
        expected_security_data_version=run.payload["security_data_version"],
        expected_security_manifest_sha256=run.payload[
            "security_data_manifest_sha256"
        ],
    )
    execution_bars_sha256 = universe_csi500_api.dataframe_sha256(execution_bars)
    execution = backtest_api.run_execution_backtest(
        walk_forward.predictions[["date", "symbol", "score"]],
        execution_bars,
        backtest_benchmark,
        config=backtest_api.ExecutionBacktestConfig(
            top_k=config.portfolio.top_k,
            rebalance_days=config.portfolio.rebalance_days,
            minimum_cross_section=config.evaluation.min_cross_section,
            initial_cash=config.backtest.initial_cash,
            board_lot=config.backtest.board_lot,
            t_plus_one=config.backtest.t_plus_one,
            reject_suspended=config.backtest.reject_suspended,
            price_limit_tolerance_bps=(
                config.backtest.price_limit_tolerance_bps
            ),
            open_price_column="raw_open",
            close_price_column="raw_close",
            benchmark_open_price_column="adj_open",
            benchmark_close_price_column="adj_close",
        ),
        fee_schedule=backtest_api.FeeSchedule.from_config(config.fees),
        price_limit_schedule=backtest_api.PriceLimitSchedule.from_config(
            config.backtest.price_limits
        ),
    )
    execution_metrics = metrics_api.calculate_portfolio_metrics(
        execution.nav,
        execution.trades,
        execution.positions,
        periods_per_year=config.backtest.annualization_days,
        risk_free_rate=config.backtest.risk_free_rate,
    )
    summary_path = reports_api.write_model_report(
        model_name,
        walk_forward,
        prediction,
        backtest,
        portfolio_metrics,
        output_dir,
        execution_backtest=execution,
        execution_metrics=execution_metrics,
    )
    calendar_table = pd.DataFrame({"date": pinned_calendar})
    artifacts._atomic_csv(calendar_table, output_dir / "evaluation_calendar.csv")
    artifacts._atomic_parquet(calendar_table, output_dir / "evaluation_calendar.parquet")
    run.payload["inference_input_version"] = 1
    run.payload["inference_calendar_sha256"] = validation_walk_forward_api.diagnostic_frame_sha256(calendar_table)

    run.payload["model"] = model_name
    run.payload["dataset_sha256"] = dataset_sha256
    run.payload["universe_version"] = universe_version
    run.payload["backtest_stock_bars_sha256"] = backtest_stock_bars_sha256
    run.payload["backtest_benchmark_sha256"] = backtest_benchmark_sha256
    run.payload["execution_bars_sha256"] = execution_bars_sha256
    run.payload["hyperparameters"] = _model_hyperparameters(config, model_name)
    if walk_forward.compute_records:
        run.payload.setdefault("environment", {})["compute"] = list(walk_forward.compute_records)
    run.payload["walk_forward_folds"] = int(len(walk_forward.fold_summary))
    run.payload["out_of_sample_prediction_rows"] = int(
        len(walk_forward.predictions)
    )
    run.payload["prediction_metrics"] = {
        key: (None if pd.isna(value) else float(value))
        for key, value in overall.iloc[0].items()
        if key not in {"scope", "period"}
    }
    run.payload["portfolio_metrics"] = _json_metrics(portfolio_metrics)
    run.payload["execution_portfolio_metrics"] = _json_metrics(
        execution_metrics
    )
    run.payload["execution_rejections"] = int(len(execution.rejections))
    prediction_path = output_dir / "predictions.parquet"
    run.payload["predictions_sha256"] = dataset_identity_api.file_hash(prediction_path)
    inventory = artifacts._artifact_sha256(output_dir)
    run.payload["model_artifact_sha256"] = inventory
    run.payload["stage_diagnostics_version"] = 1
    run.payload["stage_diagnostic_provenance"] = artifacts._stage_manifest_binding(
        walk_forward, output_dir, inventory, dataset_sha256, universe_version,
    )
    run.add_output("model_report", summary_path)
    run.add_output("predictions", prediction_path)
    run.add_output("walk_forward_results", output_dir / "walk_forward_results.csv")
    for name in artifacts._STAGE_TABLE_ATTRIBUTES:
        run.add_output(name, output_dir / (name + ".parquet"))
    run.add_output("evaluation_calendar", output_dir / "evaluation_calendar.parquet")
    run.add_output("nav", output_dir / "nav.csv")
    run.add_output("execution_nav", output_dir / "execution_nav.csv")
    run.add_output(
        "execution_rejections", output_dir / "execution_rejections.csv"
    )
    LOGGER.info(
        "%s completed: %d folds, %d OOS predictions",
        model_name,
        len(walk_forward.fold_summary),
        len(walk_forward.predictions),
    )
