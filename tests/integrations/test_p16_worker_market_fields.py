from contextlib import closing
from dataclasses import asdict
from datetime import timedelta
from decimal import Decimal
import json

from factorlab.integrations.binance_futures_trading.demo_market_feed import read_closed_bars
from factorlab.strategies.decision_runtime import InstanceDecisionRuntime
from factorlab.strategies.deployment import DeploymentStore
from factorlab.trading.storage import decode, dumps
from test_p16_history_warmup import package
from test_p16_market_data import Reader
from test_strategy_management_v2 import activate, event, Execution, NOW


def test_exchange_quote_volume_and_times_cross_isolated_worker_and_checkpoint(tmp_path):
    reader = Reader(1)
    bars, _, _ = read_closed_bars(reader, symbol='AAPL', interval='1h', start=0,
        page_boundary=reader.server, server=reader.server, receipt_clock=lambda: NOW)
    payload = decode(json.loads(dumps(asdict(bars[0]))))
    manifest, release = package(tmp_path, echo_bar=True)
    with closing(DeploymentStore(tmp_path / 'deployment.sqlite3')) as store:
        view, strategy, _, _ = activate(store, manifest, release, 'one')
        with closing(view):
            execution = Execution()
            runtime = InstanceDecisionRuntime(strategy, view, execution, allocation={'currency': 'USD'})
            observation = dict(observed_at=NOW, effective_at=payload['closed_at'],
                source=payload['source'], payload=payload)
            value = dict(event('one'), historical=True)
            value['symbols']['AAPL']['observations']['closed_bar'] = observation
            receipt = runtime.decide(value)
            checkpoint = view.checkpoint()
            expected = {key: str(value) for key, value in payload.items()}
            assert checkpoint == expected
            assert Decimal(checkpoint['quote_volume']) == Decimal('31.25')
            assert Decimal(checkpoint['quote_volume']) != Decimal(checkpoint['close']) * Decimal(checkpoint['volume'])
            assert checkpoint['available_at'] == checkpoint['received_at'] == str(NOW)
            assert payload['exchange_closed_at'] + timedelta(milliseconds=1) == payload['closed_at']
            runtime.recover()
            assert runtime.decide(value) == receipt
            assert view.checkpoint() == expected
            assert execution.calls == 0
