"""Evidence-limited consumption of actual daily StrategyPackage replay artifacts."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.evaluation.overfitting import SearchEvidence
from factorlab.metrics.robustness import bootstrap_uncertainty
from factorlab.research.cross_strategy.contracts import (
    AccountEquity, StrategyIdentity, StrategyInput, align_returns, independent_account_returns,
)
from factorlab.research.cross_strategy.diagnostics import aggregate_exposures, diagnose_returns
from factorlab.research.execution_tca.core import Benchmark, Context, Observation, analyze_order
from factorlab.trading.contracts import Market, OrderEvent, OrderIntent, OrderStatus, OrderType, Side


def _json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _frame(path):
    return pd.read_parquet(path) if Path(path).suffix == '.parquet' else pd.DataFrame(_json(path))


@dataclass(frozen=True)
class ReplayReceipts:
    strategy: StrategyInput
    account: AccountEquity
    tca: tuple[dict, ...]
    rejections: pd.DataFrame
    evidence: dict


def consume_replay(output_dir, inputs, *, run_id: str, strategy_id: str | None = None):
    """Bind replay economics to one explicitly independent, run-scoped capital pool.

    TCA orders are reconstructed single-fill analytical units, not original order
    lifecycles. Rejections remain separate because fills do not encode requested
    quantities, cancellations or rejected-order identity.
    """
    if not run_id or not run_id.strip():
        raise ValueError('explicit independent run_id required')
    out = Path(output_dir)
    study = _json(out / 'study.json')
    definition = study['definition']
    if definition['output_level'] not in {'standard', 'full'}:
        raise ValueError('standard/full replay artifacts required')
    for name, digest in study['input_hashes'].items():
        if sha256(Path(inputs[name]).read_bytes()).hexdigest() != digest:
            raise ValueError('immutable input identity mismatch: ' + name)
    nav, trades, sparse = (_frame(out / (name + '.parquet')) for name in ('nav', 'trades', 'positions'))
    nav['date'] = pd.to_datetime(nav.date, utc=True)
    index = pd.DatetimeIndex(nav.date)
    available = pd.Series(pd.to_datetime(nav.valuation_at, utc=True).array, index=index)
    currency = definition['account']['currency']
    initial = definition['account']['initial_cash']
    equity = pd.Series(nav.nav.to_numpy() * initial, index=index)
    costs = pd.Series(0., index=index)
    if not trades.empty:
        trades['date'] = pd.to_datetime(trades.date, utc=True)
        costs = trades.groupby('date').fee.sum().reindex(index, fill_value=0.)
    # The pre-window cash valuation makes the first net return nav[0]-1,
    # exactly as in ResearchEvaluation, without debiting fees a second time.
    origin = index[0] - pd.Timedelta(days=1)
    account_index = pd.DatetimeIndex([origin]).append(index)
    account = AccountEquity(run_id, 'replay-pool:' + run_id, currency,
        pd.concat([pd.Series([initial], index=[origin]), equity]),
        pd.Series(0., index=account_index),
        pd.concat([pd.Series([available.iloc[0]], index=[origin]), available]),
        costs=pd.concat([pd.Series([0.], index=[origin]), costs]))
    bars = _frame(inputs['bars'])
    bars['date'] = pd.to_datetime(bars.date, utc=True)
    calendar = pd.DataFrame(_json(inputs['calendar'])['sessions'])
    calendar['date'] = pd.to_datetime(calendar.date, utc=True)
    calendar['close'] = pd.to_datetime(calendar.close, utc=True)
    calendar['open'] = pd.to_datetime(calendar.open, utc=True)
    journal = out / 'decisions.json'
    receipts = (_json(journal) if journal.exists() else
                [json.loads(line) for line in (out / 'decision_receipts.jsonl').read_text().splitlines()])
    decisions = {pd.Timestamp(r['event_id'].removeprefix('close:')): r for r in receipts if not r['historical']}
    dense = pd.MultiIndex.from_product([index, definition['symbols']], names=['date', 'instrument_id']).to_frame(index=False)
    if sparse.empty:
        dense['quantity'] = 0.
    else:
        sparse['date'] = pd.to_datetime(sparse.date, utc=True)
        dense = dense.merge(sparse[['date', 'instrument_id', 'quantity']], how='left', validate='one_to_one')
        dense['quantity'] = dense.quantity.fillna(0.)
    dense = dense.merge(bars[['date', 'instrument_id', 'raw_close']], validate='one_to_one')
    positions = pd.DataFrame(dict(timestamp=dense.date, asset=dense.instrument_id,
        quantity=dense.quantity, price=dense.raw_close, multiplier=1., currency=currency,
        available_at=dense.date.map(available)))
    fills = pd.DataFrame(columns=['timestamp', 'asset', 'quantity', 'price', 'cost', 'currency', 'available_at'])
    if not trades.empty:
        fills = pd.DataFrame(dict(timestamp=trades.date, asset=trades.instrument_id,
            quantity=np.where(trades.side.str.lower().eq('buy'), trades.quantity, -trades.quantity),
            price=trades.price, cost=trades.fee, currency=currency,
            available_at=pd.to_datetime(trades.execution_at, utc=True)))
    identity = StrategyIdentity(strategy_id or run_id, definition['package_id'])
    strategy = StrategyInput(identity, run_id, currency, definition['market'], 'daily',
        equity / account.equity.shift().reindex(index) - 1, available,
        evidence_status='DATA_LIMITED', actual_positions=positions, fills=fills, costs=costs)
    net = independent_account_returns(strategy, account).reindex(index)
    strategy = StrategyInput(identity, run_id, currency, definition['market'], 'daily', net, available,
        evidence_status='DATA_LIMITED', actual_positions=positions, fills=fills, costs=costs)
    source_class = 'SYNTHETIC' if definition['data']['source_kind'] == 'SYNTHETIC' else 'HISTORICAL_REPLAY'
    analyses = []
    for number, trade in trades.iterrows():
        at = pd.Timestamp(trade.execution_at)
        prior = calendar.loc[calendar.close < at].iloc[-1]
        decision_at = prior.close
        receipt = decisions.get(decision_at)
        benchmark = None
        if receipt is not None:
            row = bars.loc[(bars.date == prior.date) & (bars.instrument_id == trade.instrument_id)].iloc[0]
            known = pd.Timestamp(row.get('available_at', decision_at))
            if known <= decision_at:
                benchmark = Benchmark(D(str(row.raw_close)), decision_at.to_pydatetime(),
                    'immutable-bars:' + study['input_hashes']['bars'] + ':receipt:' + receipt['digest'])
        order_id = 'reconstructed-fill:' + run_id + ':' + str(number)
        intent = OrderIntent(Market.ALPACA_US_EQUITY if definition['market'] == 'us_equity' else Market.CHINA_ASHARE,
            trade.instrument_id, Side(trade.side.upper()), OrderType.MARKET, D(str(trade.quantity)), None, order_id)
        event = OrderEvent(order_id, None, OrderStatus.FILLED, intent.quantity, D(str(trade.price)),
            at.to_pydatetime(), 'replay-trades', order_id, D(str(trade.fee)))
        context = Context(run_id, identity.label, None, currency, source_class, str(out),
            decision_at=decision_at.to_pydatetime() if receipt else None,
            decision=benchmark, fill_history_complete=True)
        analysis = analyze_order(intent, [Observation(event)], context)
        analysis.update(scope='RECONSTRUCTED_SINGLE_FILL_NOT_ORIGINAL_ORDER',
            original_requested_quantity=None, original_cancellations=None, impact='UNKNOWN',
            evidence_status='DATA_LIMITED', linked_decision_receipt=receipt['digest'] if receipt else None)
        analyses.append(analysis)
    fees = sum((a['fee'] for a in analyses), D(0))
    return ReplayReceipts(strategy, account, tuple(analyses), _frame(out / 'rejections.parquet'),
        dict(status='DATA_LIMITED', source=source_class, run_id=run_id, identity=study['identity'],
             formal_admission=False, net_equity_includes_fees=True, tca_fee=float(fees),
             ledger_fee=float(costs.sum()), fee_residual=float(fees) - float(costs.sum())))


def analyze_replays(receipts, *, weights, at, bootstrap_options=None, search: SearchEvidence | None = None):
    """Use existing risk and P19 engines; a replay count is not a search trial count."""
    strategies = tuple(r.strategy for r in receipts)
    accounts = tuple(r.account for r in receipts)
    panel = align_returns(strategies)
    exposures = aggregate_exposures(strategies, accounts, at=at)
    intervals = {s.identity.label: bootstrap_uncertainty(s.returns.to_numpy(), np.mean,
        identity=s.identity.label + ':net_mean', **(bootstrap_options or {})) for s in strategies}
    return dict(status='DATA_LIMITED', aligned=panel, exposures=exposures,
        diagnostics=diagnose_returns(panel, weights), net_mean_uncertainty=intervals,
        search=search, search_status='DECLARED' if search is not None else 'UNAVAILABLE_NO_SEARCH_LEDGER')
