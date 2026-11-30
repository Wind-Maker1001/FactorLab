"""Frozen 30-symbol causal warmup through package, worker and paper execution."""
from contextlib import ExitStack, closing
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from decimal import Decimal as D

from factorlab.dataset.identity import file_hash, json_hash
from factorlab.experiments.execution_comparison import compare_execution
from factorlab.research.alpha_discovery import funding_carry_scores, signed_targets
from factorlab.research.cross_sectional_data import ResearchPanel, eligibility
from factorlab.strategies.decision_runtime import InstanceDecisionRuntime
from factorlab.strategies.deployment import DeploymentStore, DeploymentController, OfflineAdapter
from factorlab.strategies.funding_carry_runtime import FundingCarryStrategy
from factorlab.strategies.identity import content_identity
from factorlab.strategies.loader import LoadedStrategy
from factorlab.strategies.package import install_package
from factorlab.strategies.protocol import V2
from factorlab.strategies.research_handoff import build_research_package
from factorlab.trading.contracts import Market
from factorlab.trading.control import RiskLimits, TradingController
from factorlab.trading.paper import Instrument, PaperBroker, Quote
from factorlab.trading.paper_strategy_execution import PaperStrategyExecution
from factorlab.trading.storage import PaperStore


@pytest.fixture(scope='module')
def carry_warmup():
    config = json.loads((Path(__file__).parents[2] /
        'configs/research/p14_04_alpha_discovery.json').read_text())
    direct = FundingCarryStrategy('paper-carry', config)
    symbols = direct.describe().symbols
    binding = dict(market='BINANCE_USDM', account_id='paper-carry', instance_id='carry',
                   allocation_id='local-paper', strategy_id=direct.describe().strategy_id)
    hours = pd.date_range('2025-01-01T00:00Z', periods=1440, freq='h')
    bars = {s: pd.DataFrame(dict(open=100., high=100., low=100., close=100., volume=0.,
                               quote_volume=10000000.), index=hours) for s in symbols}
    funding = {s: pd.DataFrame(dict(timestamp=hours[::8], rate=(i-15)*.00001, mark=100.))
               for i, s in enumerate(symbols)}
    def event_at(n):
        opened = hours[n]
        now = opened + pd.Timedelta(hours=1)
        contexts = {}
        for i, symbol in enumerate(symbols):
            bar = dict(effective_at=now.to_pydatetime(), observed_at=now.to_pydatetime(),
                source='deterministic-notional-fixture', payload=dict(opened_at=opened.isoformat(),
                    close='100', quote_volume='10000000'))
            history = {'closed_bar': [bar]}
            if n % 8 == 0:
                history['funding_settlement'] = [dict(effective_at=opened.to_pydatetime(),
                    observed_at=opened.to_pydatetime(), source='confirmed-fixture',
                    payload=dict(event_id=f'{symbol}:{n}', funding_rate=str((i-15)*.00001),
                                 mark_price='100'))]
            contexts[symbol] = dict(watermark=str(n), observations={'closed_bar': bar}, history=history)
        return dict(protocol=V2, binding=binding, event_id=f'hour:{n}',
            event_time=now.to_pydatetime(), data_type='closed_bar', symbols=contexts,
            account={}, allocation=dict(currency='USDT', amount=D(10000)))
    state = {}
    for n in range(1439):
        state = direct.decide(event_at(n), state).state
    final = event_at(1439)
    panel = ResearchPanel(bars, funding, {}, [])
    raw = funding_carry_scores(panel, eligibility(panel, **config['universe'])).iloc[[-1]]
    scores = raw.rank(axis=1, pct=True)
    if raw.notna().sum(axis=1).iloc[0] < config['minimum_assets']:
        scores[:] = np.nan
    unused = scores * np.nan
    expected = signed_targets(scores, unused, unused, config['portfolio'],
        initial_state=state['portfolio'] or None).iloc[-1]
    return config, binding, state, final, expected


def test_frozen_research_package_to_persistent_paper(tmp_path, carry_warmup):
    config, binding, checkpoint, event, expected = carry_warmup
    artifact = tmp_path / 'research-input.json'
    artifact.write_text(json.dumps(dict(symbols=list(expected.index), hours=1440,
        quote_volume='explicit-notional', fixture='deterministic-causal')), encoding='utf-8')
    contract = dict(config=config, config_sha256=json_hash(config), code_commit='a'*40,
        input_identity={'fixture': file_hash(artifact)}, source_identity={'fixture': file_hash(artifact)})
    audit = tmp_path / 'research-audit.json'
    audit.write_text(json.dumps({binding['strategy_id']: {'passed': True}}))
    manifest = build_research_package(strategy_id=binding['strategy_id'], strategy_version='1',
        account_id=binding['account_id'], contract=contract,
        artifacts={'input-fixture': dict(path=str(artifact), sha256=file_hash(artifact)),
                   'research-audit': dict(path=str(audit), sha256=file_hash(audit))},
        code_commit='b'*40, destination=tmp_path / 'carry.zip')
    release, _ = install_package(tmp_path / 'carry.zip', tmp_path / 'releases')
    with ExitStack() as stack:
        strategy = stack.enter_context(closing(LoadedStrategy.from_strategy_package(release, trusted=True)))
        registry = stack.enter_context(closing(DeploymentStore(tmp_path / 'deploy.sqlite')))
        registry.register_instance(binding)
        view = stack.enter_context(closing(registry.for_instance('carry')))
        view.request(manifest, dict(schema='FACTORLAB_CHAMPION_PROMOTION_V2', binding=binding,
            selection_id='fixture', decision='PROMOTE', qualified=True, strictly_better=True,
            expected_active=None, package_id=manifest['package_id'], evidence=manifest['evidence']))
        deployment = DeploymentController(view, OfflineAdapter(), load_strategy=lambda _: strategy)
        assert deployment.step()['active'] == manifest['package_id']
        # Seed the causal direct-runtime checkpoint using the same durable receipt
        # API as normal decisions; it contains no executable target intents.
        seed_event = dict(event, event_id='warmup-checkpoint')
        seed = view.commit_decision(manifest['package_id'], seed_event['event_id'],
            content_identity(seed_event), dict(protocol=V2, kind='target_weights', targets={},
            orders=[], cancellations=[], state=checkpoint), event=seed_event,
            expected_checkpoint=view.checkpoint(), expected_watermark=view.snapshot()['watermark'])
        view.acknowledge(seed)
        now = event['event_time']
        paper_path = tmp_path / 'paper.sqlite'
        def owner():
            store = stack.enter_context(closing(PaperStore(str(paper_path))))
            broker = PaperBroker(Market.BINANCE_USDM, binding['account_id'],
                tuple(Instrument(s, 'USDT') for s in expected.index), {'USDT': D(10000)}, fee_rate=D(0))
            c = TradingController(broker, store, clock=lambda: now,
                limits=RiskLimits(D(10000), D(10000), D(10000), 100))
            adapter = PaperStrategyExecution(c, binding=binding,
                steps={s: D('.000001') for s in expected.index}, capital_limit=D(10000),
                quotes=lambda _: [Quote(s, D(100), now) for s in expected.index])
            return c, adapter
        c, adapter = owner()
        runtime = InstanceDecisionRuntime(strategy, view, adapter, allocation=event['allocation'])
        receipt = runtime.decide(event)
        actual = receipt['decision']['targets']
        assert set(actual) == set(expected.index)
        for symbol in expected.index:
            assert float(actual[symbol]) == pytest.approx(expected[symbol])
        assert sum(abs(w) for w in actual.values()) == pytest.approx(D('.8'))
        count = len(c.broker.state.orders)
        assert count > 0
        c, adapter = owner()
        c.reconcile()
        runtime = InstanceDecisionRuntime(strategy, view, adapter, allocation=event['allocation'])
        runtime.recover()
        assert runtime.decide(event) == receipt
        adapter.execute(receipt)
        assert len(c.broker.state.orders) == count
        held = {p.instrument_id: p.quantity for p in c.account().positions}
        deviation = sum(abs(float(held.get(s, D(0))*100/D(10000))-float(expected[s]))
                        for s in expected.index)
        start, end = now.isoformat(), (pd.Timestamp(now)+pd.Timedelta(hours=1)).isoformat()
        identity = dict(strategy_id=binding['strategy_id'], config_hash=json_hash(config),
                        package_hash=manifest['package_id'], currency='USDT')
        def source(row):
            return dict(identity=identity, window=[start, end], rows=[dict(start=start, end=end, **row)])
        # Constant fixture prices produce zero observed interval P&L. Deviation
        # is derived from confirmed simulated inventory, including lot rounding.
        net = float(c.broker.state.cash['USDT']/D(10000)-1)
        report = compare_execution(identity=identity, window=[start, end],
            research=source(dict(target_return=0.)), execution=source(dict(actual_net_return=net,
                fees=0., position_deviation=deviation)))
        assert report['portfolio_metrics']['actual_net_return'] == 0
        assert report['portfolio_metrics']['position_deviation'] < .000001
