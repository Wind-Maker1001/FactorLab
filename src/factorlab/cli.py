"""Command-line parsing, dispatch, and reproducible run finalization."""

import argparse
from datetime import date, datetime
import logging
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional
import factorlab.errors as errors_api

LOGGER = logging.getLogger("factorlab")


def _manifest_arguments(arguments: argparse.Namespace) -> Dict[str, Any]:
    """Convert argparse values to stable JSON scalars for RunManifest."""

    result: Dict[str, Any] = {}
    for name, value in vars(arguments).items():
        if isinstance(value, (date, datetime)):
            result[name] = value.isoformat()
        elif isinstance(value, Path):
            result[name] = str(value)
        else:
            result[name] = value
    return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="factorlab",
        description="FactorLab research pipeline (NO LIVE MONEY)",
    )
    parser.add_argument("--log-level", default="INFO", choices=("DEBUG", "INFO", "WARNING", "ERROR"))
    subparsers = parser.add_subparsers(dest="command", required=True)
    from factorlab.cross_market.cli import add_parser as add_cross_market_parser
    add_cross_market_parser(subparsers)
    demo = subparsers.add_parser("demo", help="Offline synthetic four-model software demonstration")
    demo.add_argument("--output", required=True, type=Path)
    demo.add_argument("--seed", default=42, type=int)
    for name in ("audit", "download-data", "build-dataset", "evaluate-factors"):
        command = subparsers.add_parser(name)
        command.add_argument("--config", required=True)
    importer = subparsers.add_parser("import-universe")
    importer.add_argument("--config", required=True)
    importer.add_argument(
        "--input",
        required=True,
        dest="input_path",
        help=(
            "CSV/Parquet with exact date,symbol snapshots or explicit "
            "inclusive symbol,entry_date,exit_date intervals"
        ),
    )
    security_importer = subparsers.add_parser("import-security-data")
    security_importer.add_argument("--config", required=True)
    security_importer.add_argument(
        "--status",
        required=True,
        dest="status_path",
        help="CSV/Parquet with date,symbol,trade_status,is_st",
    )
    security_importer.add_argument(
        "--listings",
        required=True,
        dest="listings_path",
        help="CSV/Parquet with symbol,listing_date",
    )
    market_importer = subparsers.add_parser("import-market-data")
    market_importer.add_argument("--config", required=True)
    market_importer.add_argument("--stocks", required=True, dest="stock_path")
    market_importer.add_argument("--benchmark", required=True, dest="benchmark_path")
    market_importer.add_argument(
        "--source", required=True,
        help="Verifiable original data source; not a claim of authority",
    )
    market_importer.add_argument("--source-version", required=True)
    market_importer.add_argument("--qualification-manifest", default=None,
                                 help="Replayable v2 evidence package; synthetic packages remain SOFTWARE_ONLY")
    walk_forward = subparsers.add_parser("walk-forward")
    walk_forward.add_argument("--config", required=True)
    walk_forward.add_argument(
        "--model",
        required=True,
        choices=("factor_score", "ridge", "lightgbm", "xgboost"),
    )
    comparison = subparsers.add_parser("compare-models")
    comparison.add_argument("--config", required=True)
    activation = subparsers.add_parser("activate-forward")
    activation.add_argument("--config", required=True)
    activation.add_argument("--date", required=True, type=date.fromisoformat)
    freeze_model = subparsers.add_parser("freeze-forward-model")
    freeze_model.add_argument("--config", required=True)
    forward_signal = subparsers.add_parser("forward-signal")
    forward_signal.add_argument("--config", required=True)
    forward_signal.add_argument("--date", required=True, type=date.fromisoformat)
    forward_signal.add_argument("--reissue-reason")
    forward_signal.add_argument("--version")
    forward_evaluation = subparsers.add_parser("evaluate-forward")
    forward_evaluation.add_argument("--config", required=True)
    forward_evaluation.add_argument("--as-of", required=True, type=date.fromisoformat)
    forward_evaluation.add_argument("--start", type=date.fromisoformat)
    forward_evaluation.add_argument("--end", type=date.fromisoformat)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = _parser()
    arguments = parser.parse_args(argv)
    if arguments.command == "cross-market":
        from factorlab.cross_market.cli import run_command
        try:
            return run_command(arguments)
        except (OSError, ValueError, errors_api.FactorLabError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
    if arguments.command == "demo":
        from factorlab.demo import run
        try:
            result = run(arguments.output, seed=arguments.seed)
        except (OSError, ValueError, errors_api.FactorLabError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(result["warning"])
        print(Path(arguments.output) / "manifest.json")
        return 0
    import factorlab.config as config_api
    import factorlab.data.download_status as data_download_status_api
    import factorlab.forward as forward_api
    import factorlab.reproducibility as reproducibility_api
    from factorlab.application import data_ingestion, dataset_workflow, forward_workflow, market_inputs, model_comparison, model_training

    logging.basicConfig(
        level=getattr(logging, arguments.log_level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        config = config_api.load_config(arguments.config)
        if arguments.command == "forward-signal":
            config = forward_workflow._forward_runtime_config(config, arguments.date)
        elif arguments.command == "evaluate-forward":
            config = forward_workflow._forward_runtime_config(config, arguments.as_of)
    except errors_api.FactorLabError as exc:
        LOGGER.error("%s", exc)
        return 2
    try:
        reproducibility_api.set_random_seed(config.seed)
        run = reproducibility_api.RunManifest(config, arguments.command, _manifest_arguments(arguments))
    except Exception as exc:
        LOGGER.error(
            "Cannot initialise reproducible run manifest: %s: %s",
            type(exc).__name__,
            exc,
        )
        return 2
    LOGGER.info("Run ID: %s", run.run_id)
    try:
        if arguments.command in {
            "build-dataset", "evaluate-factors", "walk-forward", "compare-models",
            "activate-forward", "freeze-forward-model", "forward-signal",
            "evaluate-forward",
        }:
            data_download_status_api.assert_no_unresolved(market_inputs._download_guard_root(config))
        if arguments.command == "audit":
            data_ingestion.command_audit(config, run)
        elif arguments.command == "download-data":
            data_ingestion.command_download(config, run)
        elif arguments.command == "import-universe":
            data_ingestion.command_import_universe(config, run, arguments.input_path)
        elif arguments.command == "import-security-data":
            data_ingestion.command_import_security_data(
                config,
                run,
                arguments.status_path,
                arguments.listings_path,
            )
        elif arguments.command == "import-market-data":
            import_args = {}
            if arguments.qualification_manifest is not None:
                import_args["qualification_manifest"] = arguments.qualification_manifest
            data_ingestion.command_import_market_data(config, run, arguments.stock_path, arguments.benchmark_path,
                                       arguments.source, arguments.source_version, **import_args)
        elif arguments.command == "build-dataset":
            dataset_workflow.command_build_dataset(config, run)
        elif arguments.command == "evaluate-factors":
            dataset_workflow.command_evaluate(config, run)
        elif arguments.command == "walk-forward":
            model_training.command_walk_forward(config, run, arguments.model)
        elif arguments.command == "compare-models":
            model_comparison.command_compare_models(config, run)
        elif arguments.command == "activate-forward":
            forward_workflow.command_activate_forward(config, run, arguments.date)
        elif arguments.command == "freeze-forward-model":
            forward_workflow.command_freeze_forward_model(config, run)
        elif arguments.command == "forward-signal":
            forward_workflow.command_forward_signal(
                config,
                run,
                arguments.date,
                reissue_reason=arguments.reissue_reason,
                version=arguments.version,
            )
        elif arguments.command == "evaluate-forward":
            forward_workflow.command_evaluate_forward(
                config, run, arguments.as_of, start=arguments.start, end=arguments.end
            )
        else:  # argparse prevents this branch
            raise errors_api.FactorLabError("Unsupported command %s" % arguments.command)
    except (errors_api.FactorLabError, OSError, ValueError) as exc:
        try:
            run.finish("failed", str(exc))
        except Exception as manifest_exc:
            LOGGER.error(
                "Cannot finalise failed run manifest (original error: %s): %s: %s",
                exc,
                type(manifest_exc).__name__,
                manifest_exc,
            )
        LOGGER.error("%s", exc)
        return 1
    except Exception as exc:
        try:
            run.finish("failed", "%s: %s" % (type(exc).__name__, exc))
        except Exception as manifest_exc:
            LOGGER.error(
                "Cannot finalise failed run manifest (original error: %s: %s): %s: %s",
                type(exc).__name__,
                exc,
                type(manifest_exc).__name__,
                manifest_exc,
            )
        LOGGER.exception("Unexpected failure")
        return 1
    try:
        run.finish("success")
        if arguments.command == "forward-signal":
            signals_path = run.payload.get("outputs", {}).get("forward_signals")
            if not isinstance(signals_path, str) or not signals_path:
                raise errors_api.FactorLabError(
                    "Forward signal run has no published signal output to finalize"
                )
            finalized = forward_api.finalize_signal_record(Path(signals_path).parent, run.path)
            LOGGER.info(
                "Finalized append-only forward signal receipt: %s",
                finalized.completion_path,
            )
        elif arguments.command == "evaluate-forward":
            from factorlab.reports.forward import finalize_forward_evaluation_report

            directory = run.payload.get("outputs", {}).get("forward_evaluation_report")
            if not isinstance(directory, str) or not directory:
                raise errors_api.FactorLabError("Forward evaluation run has no published report to finalize")
            finalize_forward_evaluation_report(Path(directory), run.path)
    except Exception as exc:
        try:
            run.finish("failed", "signal/run finalization failed: %s" % exc)
        except Exception:
            LOGGER.exception("Cannot mark failed signal finalization in run manifest")
        LOGGER.error(
            "Command completed but its success evidence could not be finalised: %s: %s",
            type(exc).__name__,
            exc,
        )
        return 1
    LOGGER.info("Manifest: %s", run.path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
