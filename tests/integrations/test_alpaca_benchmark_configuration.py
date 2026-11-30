from datetime import datetime, timezone

import pytest

from factorlab.integrations.alpaca import strategy_instances


class BeforeStoreOpen(Exception):
    pass


def test_yahoo_configuration_wires_independent_provider_before_account_recovery(tmp_path, monkeypatch):
    requests = []

    def provider(*, clock):
        requests.append(clock())
        return 'independent-total-return-provider'

    monkeypatch.setattr('factorlab.integrations.alpaca.benchmark_data.YahooSP500TRProvider', provider)

    def stop(_):
        raise BeforeStoreOpen

    monkeypatch.setattr(strategy_instances, 'PortfolioStore', stop)
    instance = strategy_instances.StrategyInstances.__new__(strategy_instances.StrategyInstances)
    now = datetime(2026, 11, 29, tzinfo=timezone.utc)
    with pytest.raises(BeforeStoreOpen):
        instance.__init__(tmp_path, None, {
            'benchmark_source': {'provider': 'yahoo', 'series_id': '^SP500TR'},
        }, clock=lambda: now)
    assert requests == [now]
    assert instance.benchmark_provider == 'independent-total-return-provider'


@pytest.mark.parametrize('series', ['^GSPC', 'SPY', 'QQQ'])
def test_yahoo_runtime_configuration_rejects_substitute_before_store_or_broker_io(tmp_path, series):
    with pytest.raises(ValueError, match='prohibited or unsupported benchmark'):
        strategy_instances.StrategyInstances(tmp_path, None, {
            'benchmark_source': {'provider': 'yahoo', 'series_id': series},
        }, clock=lambda: datetime(2026, 11, 29, tzinfo=timezone.utc))
    assert not (tmp_path / 'portfolio.sqlite3').exists()
