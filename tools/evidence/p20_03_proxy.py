"""Reproduce frozen model fusion in an explicitly adjusted-price proxy account.

This is engineering evidence, not nominal-price financial admission. No models
are retrained. Fee, settlement and zero separate-action assumptions are frozen
before the canonical/reverse tie comparison, never selected by account returns.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.application.prediction_ensemble import execute_ensemble
from factorlab.cross_market.adapters import USEquityAdapter, ActionLedger, DatedFees, FeePeriod
from factorlab.cross_market.calendar import us_calendar
from factorlab.cross_market.identity import IdentityRegistry, DynamicUniverse
from factorlab.dataset.identity import file_hash, json_hash
from factorlab.evaluation.research import EvaluationContext, ResearchEvaluation
from factorlab.models.ensemble import EnsembleDefinition, EnsembleMember, fuse_predictions
from factorlab.models.receipts import PredictionReceipt, upgrade_exchange


QUALIFICATION = "HISTORICAL_REUSE_PSEUDO_OOS_ADJUSTED_PRICE_ENGINEERING_PROXY"


def run(suite_root, bundle_root, price_root, output, *, year=2023, sessions=10):
    output.mkdir(parents=True, exist_ok=False)
    manifest = json.loads((bundle_root / str(year) / "manifest.json").read_text())
    if json_hash({key: value for key, value in manifest.items() if key != "bundle_id"}) != manifest["bundle_id"]:
        raise ValueError("matrix manifest identity mismatch")
    keys_path = bundle_root / str(year) / "test.csv"
    arrays_path = bundle_root / str(year) / "test.npz"
    for path in (keys_path, arrays_path):
        if file_hash(path) != manifest["artifacts"][path.name]:
            raise ValueError("matrix identity mismatch")
    keys = pd.read_csv(keys_path)
    dates = pd.DatetimeIndex(sorted(pd.to_datetime(keys.date).unique()))[:sessions + 1]
    signal_dates = dates[:-1]
    calendar = us_calendar(dates[0], dates[-1] + pd.Timedelta(days=10))
    x = np.load(arrays_path, allow_pickle=False)["features"]
    members, sources, reloads = {}, {}, {}
    for model in ("factor_score", "ridge", "lightgbm"):
        root = suite_root / f"{year}-fl-{model}-20261203" / "model"
        info = json.loads((root / "result.json").read_text())
        if json_hash({key: value for key, value in info.items() if key != "result_id"}) != info["result_id"]:
            raise ValueError("model result identity mismatch")
        checkpoint = root / info["checkpoint"]["path"]
        prediction_path = root / info["predictions"]["test"]["path"]
        if file_hash(checkpoint) != info["checkpoint"]["sha256"] or file_hash(prediction_path) != info["predictions"]["test"]["sha256"]:
            raise ValueError("model checkpoint/prediction identity mismatch")
        original = pd.read_csv(prediction_path)
        if not original[["date", "symbol"]].equals(keys):
            raise ValueError("prediction/matrix keys differ")
        if model == "ridge":
            with np.load(checkpoint, allow_pickle=False) as frozen:
                recreated = x @ frozen["coefficients"] + frozen["intercept"]
        elif model == "factor_score":
            weights = json.loads(checkpoint.read_text())
            recreated = x @ np.array([weights.get(name, 0.) for name in manifest["features"]])
        else:
            import lightgbm as lgb
            recreated = lgb.Booster(model_file=str(checkpoint)).predict(x, num_threads=1)
        np.testing.assert_allclose(recreated, original.score, atol=1e-12, rtol=1e-10)
        reloads[model] = {"checkpoint": info["checkpoint"]["sha256"], "prediction_rows": len(original), "max_absolute_error": float(np.max(np.abs(recreated - original.score)))}
        selected = original.loc[pd.to_datetime(original.date).isin(signal_dates)].copy()
        replay = [calendar.at(date, "close") for date in pd.to_datetime(selected.date)]
        upgraded = upgrade_exchange(selected,
            implementation_id=info["implementation"], training_data_id=manifest["bundle_id"],
            experiment_id=info["identity"]["protocol_id"], window_id=str(year),
            source_ids=(file_hash(prediction_path), info["result_id"]),
            preprocessor_id=json_hash(manifest["identity"]["preprocessing"]),
            input_geometry_id=json_hash({"features": manifest["features"], "dtype": manifest["dtype"]}),
            replay_available_at=replay)
        upgraded.save(output / (model + "_receipt.json"))
        PredictionReceipt.load(output / (model + "_receipt.json"), expected_id=upgraded.receipt_id)
        members[model] = upgraded
        sources[model] = dict(model_id=upgraded.provenance.model_id, receipt_id=upgraded.receipt_id,
                              source_result_id=info["result_id"])
    universe = members["ridge"].predictions[["date", "symbol"]]
    symbols = sorted(universe.symbol.unique())
    bars, aliases, price_ids = [], [], {}
    for symbol in symbols:
        source = price_root / "csv" / (symbol + ".csv")
        price_ids[symbol] = file_hash(source)
        frame = pd.read_csv(source, parse_dates=["date"])
        frame = frame.loc[frame.date.isin(dates)]
        if not pd.DatetimeIndex(frame.date).equals(dates):
            raise ValueError("proxy price calendar gap")
        listed = pd.Timestamp("2010-01-04")
        aliases.append(dict(instrument_id=symbol, symbol=symbol, market="US", exchange="XNYS",
            asset_class="equity", currency="USD", security_type="common_stock",
            listing_date=listed, delisting_date=pd.NaT, source_identity="PROXY_FIXED_MEMBERSHIP_" + symbol,
            evidence=QUALIFICATION, available_at=listed.tz_localize("UTC"), valid_from=listed, valid_to=pd.NaT))
        for row in frame.itertuples():
            bars.append(dict(date=row.date, instrument_id=symbol, raw_open=row.open, raw_close=row.close,
                adj_open=row.open, adj_close=row.close, volume=row.volume, amount=row.volume * row.close,
                halted=False, available_at=calendar.at(row.date, "close")))
    registry = IdentityRegistry(pd.DataFrame(aliases))
    ledger = ActionLedger(pd.DataFrame(columns=ActionLedger.COLUMNS), coverage_start=dates[0], coverage_end=dates[-1],
        instrument_ids=symbols, version="PROXY_ADJUSTED_COORDINATES_NO_SEPARATE_ACTIONS")
    fees = DatedFees([FeePeriod(dates[0].date().isoformat(), dates[-1].date().isoformat(),
                               commission_per_share=.001, minimum=.2, sell_bps=.2)],
                     "ENGINEERING_SCENARIO_NOT_HISTORICAL_US_TARIFF")
    adapter = USEquityAdapter(calendar, DynamicUniverse(registry, "US", "FIXED_PROXY_UNIVERSE"), ledger, fees)
    bars = pd.DataFrame(bars)
    benchmark = pd.DataFrame(dict(date=dates, benchmark_nav=1., benchmark_return=0.))
    evaluator = ResearchEvaluation(EvaluationContext(manifest["bundle_id"], json_hash(symbols), "label",
        manifest["identity"]["protocol_id"], "cash", tuple(dates.strftime("%Y-%m-%d")), 1, source_kind="REAL_CANDIDATE"))
    signal_evaluator = ResearchEvaluation(EvaluationContext(manifest["bundle_id"], json_hash(symbols), "label",
        manifest["identity"]["protocol_id"], "cash", tuple(signal_dates.strftime("%Y-%m-%d")), 1, source_kind="REAL_CANDIDATE"))
    partitions = manifest["partitions"]
    folds = pd.DataFrame([dict(fold=year, train_end=pd.Timestamp(partitions["train"]["end"]) + pd.Timedelta(days=1),
        validation_start=partitions["valid"]["start"], validation_end=pd.Timestamp(partitions["valid"]["end"]) + pd.Timedelta(days=1),
        test_start=dates[0], test_end=dates[-1] + pd.Timedelta(days=1), label_end=partitions["train"]["end"])])
    labels = pd.read_csv(suite_root / f"{year}-fl-ridge-20261203" / "model" / "test_predictions.csv")
    labels = labels.loc[pd.to_datetime(labels.date).isin(signal_dates), ["date", "symbol", "label"]]
    results = {}
    for method in ("score", "zscore", "rank"):
        definition = EnsembleDefinition("engineering-three-model", "1", tuple(
            EnsembleMember(name, 1/3) for name in members), method, 3, 1., 5)
        fusion = fuse_predictions(definition, members, universe=universe, experiment_id="p20-03-proxy", window_id=str(year))
        definition.save(output / (method + "_definition.json"))
        fusion.receipt.save(output / (method + "_receipt.json"))
        diagnostics = signal_evaluator.ensemble(method, fusion, members, labels=labels, folds=folds, top_k=5)
        for table, frame in diagnostics.tables.items():
            frame.to_csv(output / (method + "_" + table + ".csv"), index=False)
        paths = {}
        accounts = {}
        for tie in ("canonical", "reverse"):
            account = execute_ensemble(fusion, adapter=adapter, bars=bars, signal_dates=signal_dates,
                start=dates[0], end=dates[-1], benchmark=benchmark, evaluator=evaluator,
                name=method + "-" + tie, initial_cash=100_000, top_k=5, rebalance_every=1, tie_order=tie)
            daily, trades = account.daily, account.execution.trades
            np.testing.assert_allclose(daily.strategy_nav * 100_000,
                daily.cash + daily.market_value + daily.dividend_receivable, atol=1e-7)
            signed_flows = np.where(trades.side.eq("buy"), -1, 1) * trades.quantity * trades.price - trades.fee
            cash_flows = pd.Series(signed_flows.to_numpy(), index=trades.date).groupby(level=0).sum()
            np.testing.assert_allclose(daily.cash, 100_000 + daily.date.map(cash_flows).fillna(0).cumsum(), atol=1e-7)
            daily.to_csv(output / (method + "_" + tie + "_account.csv"), index=False)
            trades.to_csv(output / (method + "_" + tie + "_trades.csv"), index=False)
            account.targets.to_csv(output / (method + "_" + tie + "_targets.csv"), index=False)
            account.execution.positions.to_csv(output / (method + "_" + tie + "_positions.csv"), index=False)
            paths[tie] = dict(trades=len(trades), total_cost=float(daily.transaction_cost.sum()),
                             final_proxy_nav=float(daily.strategy_nav.iloc[-1]))
            accounts[tie] = account
        left = accounts["canonical"].targets.groupby("date").symbol.agg(set)
        right = accounts["reverse"].targets.groupby("date").symbol.agg(set)
        paths["tie_sensitivity"] = dict(changed_candidate_dates=int(sum(a != b for a, b in zip(left, right))),
            candidate_symmetric_difference=sum(len(a ^ b) for a, b in zip(left, right)),
            maximum_nav_difference=float((accounts["canonical"].daily.strategy_nav - accounts["reverse"].daily.strategy_nav).abs().max()),
            changed_trade_rows=len(set(map(tuple, accounts["canonical"].execution.trades.astype(str).to_numpy())) ^ set(map(tuple, accounts["reverse"].execution.trades.astype(str).to_numpy()))))
        paths["tie_sensitivity"].update(
            maximum_cash_difference=float((accounts["canonical"].daily.cash - accounts["reverse"].daily.cash).abs().max()),
            maximum_market_value_difference=float((accounts["canonical"].daily.market_value - accounts["reverse"].daily.market_value).abs().max()),
            total_cost_difference=paths["canonical"]["total_cost"] - paths["reverse"]["total_cost"])
        paths["prediction_diagnostics"] = {key: metric.value for key, metric in diagnostics.metrics.items()}
        paths["tie_fraction"] = diagnostics.tables["ties"].groupby("model").tie_fraction.mean().to_dict()
        results[method] = paths
    summary = dict(qualification=QUALIFICATION, sessions=len(dates), signal_sessions=len(signal_dates),
        securities=len(symbols), sources=sources, checkpoint_reloads=reloads, prices=price_ids,
        assumptions=dict(price_basis="adjusted OHLC proxy, NOT nominal executions", actions="no separate cash/actions in adjusted coordinates",
            membership="fixed 23-name snapshot, NOT PIT", fees=".001/share minimum .2, sell .2bps scenario", slippage=0,
            settlement="existing US calendar T+2 for 2023", terminal="marked holdings, no forced liquidation",
            benchmark="cash", tie_orders=["canonical", "reverse"]), results=results)
    (output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, allow_nan=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("suite-root", "bundle-root", "price-root", "output"):
        parser.add_argument("--" + argument, type=Path, required=True)
    parser.add_argument("--year", type=int, default=2023)
    parser.add_argument("--sessions", type=int, default=10)
    run(**vars(parser.parse_args()))
