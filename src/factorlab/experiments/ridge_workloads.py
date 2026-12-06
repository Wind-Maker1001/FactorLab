"""Offline monthly Ridge trainer and V179/V182 StrategyPackage builder."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

from types import SimpleNamespace
import re

from factorlab.strategies.v69_universe import TICKERS


def train_and_build(args, *, inputs=None, target_month=None):
    import pandas as pd
    from factorlab.strategies.qlib_blend_ridge import train_monthly_ridge_artifact
    from factorlab.strategies.v179_v182_runtime import build_v179_package, build_v182_package

    if inputs is None:
        close, market_index, file_hashes = load_frozen_market(args.market_dir, args.benchmark, end=args.end)
    else:
        bars = {symbol: pd.read_parquet(inputs[symbol]) for symbol in TICKERS}
        close = pd.DataFrame({symbol: bars[symbol]['close'] for symbol in TICKERS})
        market_index = pd.read_parquet(inputs['^SP500TR'])['close']
        if args.end is not None:
            close = close.loc[:args.end]
            market_index = market_index.loc[:args.end]
        file_hashes = {f'{symbol}.parquet': _file_sha256(inputs[symbol]) for symbol in TICKERS}
        file_hashes[args.benchmark.name] = _file_sha256(args.benchmark)
    generated_at = args.generated_at or datetime.now(timezone.utc).isoformat()
    artifact = train_monthly_ridge_artifact(
        close,
        market_index,
        omit_sndk=args.omit_sndk,
        **({'target_month': target_month} if getattr(args, 'target_month_only', False) else {}),
        provenance={
            'benchmark_series': '^SP500TR',
            'market_dir': args.market_dir.name,
            'benchmark_file': args.benchmark.name,
            'input_sha256': file_hashes,
            'requested_end': args.end,
            'generated_at': generated_at,
            **getattr(args, 'input_provenance', {}),
        },
    )
    if target_month is not None and target_month not in artifact['models']:
        raise ValueError('Requested target_month has no fitted model: ' + target_month)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(artifact, indent=2, sort_keys=True, allow_nan=False) + '\n', encoding='utf-8')
    latest_month = sorted(artifact['models'])[-1] if artifact['models'] else None
    latest_entry = artifact['models'][latest_month] if latest_month else None
    summary = {
        'output': str(args.output),
        'artifact_sha256': artifact['artifact_sha256'],
        'omit_sndk': artifact['omit_sndk'],
        'covered_start': artifact['covered_start'],
        'covered_end': artifact['covered_end'],
        'generated_at': generated_at,
        'fitted_months': len(artifact['models']),
        'insufficient_months': len(artifact['insufficient_months']),
        'latest_model_month': latest_month,
        'latest_train_cutoff': None if latest_entry is None else latest_entry['train_cutoff'],
        'latest_label_maturity_date': None if latest_entry is None else latest_entry.get('label_maturity_date'),
        'latest_effective_from_signal_date': None if latest_entry is None else latest_entry['effective_from_signal_date'],
        'size_bytes': args.output.stat().st_size,
    }
    if args.build_packages_dir is not None:
        args.build_packages_dir.mkdir(parents=True, exist_ok=True)
        evidence = {
            'offline_training': True,
            'benchmark_series': '^SP500TR',
            'covered_end': artifact['covered_end'],
            'generated_at': generated_at,
        }
        v179_manifest = build_v179_package(
            account_id=args.account_id,
            capital=args.capital,
            model_artifact=artifact,
            code_commit=args.code_commit,
            destination=args.build_packages_dir / 'v179_trend_blend.zip',
            evidence=evidence,
            omit_sndk=args.omit_sndk,
            migration=args.migration,
        )
        v182_manifest = build_v182_package(
            account_id=args.account_id,
            capital=args.capital,
            model_artifact=artifact,
            code_commit=args.code_commit,
            destination=args.build_packages_dir / 'v182_recovery_blend.zip',
            evidence=evidence,
            omit_sndk=args.omit_sndk,
            migration=args.migration,
        )
        summary['v179_package_id'] = v179_manifest['package_id']
        summary['v182_package_id'] = v182_manifest['package_id']
    return summary


def _file_sha256(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def load_frozen_market(market_dir: Path, benchmark_path: Path, *, end: str | None = None):
    import pandas as pd

    bars = {}
    file_hashes = {}
    for symbol in TICKERS:
        p = market_dir / f'{symbol}.parquet'
        df = pd.read_parquet(p)
        if end is not None:
            df = df.loc[:end]
        bars[symbol] = df
        file_hashes[f'{symbol}.parquet'] = _file_sha256(p)
    close = pd.DataFrame({s: q['close'] for s, q in bars.items()}).reindex(columns=TICKERS)
    bench_df = pd.read_parquet(benchmark_path)
    if end is not None:
        bench_df = bench_df.loc[:end]
    file_hashes[benchmark_path.name] = _file_sha256(benchmark_path)
    return close, bench_df['close'], file_hashes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--market-dir', type=Path, required=True)
    parser.add_argument('--benchmark', type=Path, required=True)
    parser.add_argument('--end', default=None, help='Optional inclusive YYYY-MM-DD session cutoff')
    parser.add_argument('--omit-sndk', action='store_true')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--build-packages-dir', type=Path, default=None)
    parser.add_argument('--account-id', default='paper-example')
    parser.add_argument('--capital', default='50000')
    parser.add_argument('--code-commit', default='0' * 40)
    parser.add_argument(
        '--migration',
        default='artifact_refresh',
        choices=('artifact_refresh', 'wait_flat'),
        help='StrategyPackage migration policy (default: artifact_refresh for position-preserving monthly refresh)',
    )
    parser.add_argument('--generated-at', default=None, help='Optional ISO-8601 UTC generation timestamp')
    args = parser.parse_args(argv)

    summary = train_and_build(args)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


RIDGE_INPUTS = frozenset((*TICKERS, '^SP500TR'))


def validate_ridge_parameters(params):
    if not isinstance(params.get('target_month'), str) or not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', params['target_month']):
        raise ValueError('target_month must be YYYY-MM')
    stamp = params.get('generated_at')
    if not isinstance(stamp, str) or datetime.fromisoformat(stamp).utcoffset() != timezone.utc.utcoffset(None):
        raise ValueError('generated_at must be an ISO-8601 UTC timestamp')
    if params.get('end') is not None:
        datetime.strptime(params['end'], '%Y-%m-%d')
    for name in ('omit_sndk', 'build_packages', 'target_month_only'):
        if name in params and type(params[name]) is not bool:
            raise ValueError(name + ' must be boolean')
    if params.get('migration', 'artifact_refresh') not in ('artifact_refresh', 'wait_flat'):
        raise ValueError('Unsupported migration')


def run_registered_ridge(params, inputs, output, commit):
    validate_ridge_parameters(params)
    if set(inputs) != RIDGE_INPUTS:
        raise ValueError('All eight original symbols and ^SP500TR benchmark are required')
    if not re.fullmatch('[a-f0-9]{40}', commit) or commit == '0' * 40:
        raise ValueError('A real source commit is required')
    args = SimpleNamespace(
        market_dir=Path(inputs[TICKERS[0]]).parent, benchmark=Path(inputs['^SP500TR']),
        end=params.get('end'), generated_at=params['generated_at'],
        target_month_only=params.get('target_month_only', False),
        input_provenance={key: params[key] for key in
                          ('source_identity', 'input_identity', 'data_revisions') if key in params},
        omit_sndk=params.get('omit_sndk', False), output=output / 'ridge_artifact.json',
        build_packages_dir=output / 'packages' if params.get('build_packages', False) else None,
        account_id=params.get('account_id', 'paper-example'), capital=params.get('capital', '50000'),
        migration=params.get('migration', 'artifact_refresh'), code_commit=commit,
    )
    return train_and_build(args, inputs=inputs, target_month=params['target_month'])
