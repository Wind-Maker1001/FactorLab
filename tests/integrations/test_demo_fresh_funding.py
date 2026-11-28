from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from factorlab.integrations.binance_futures_trading.demo_portfolio_adapter import DemoPortfolioAdapter


def test_independent_baseline_preserves_legacy_events_and_postbaseline_reconciliation():
    baseline = datetime(2026, 11, 28, 15, 8, tzinfo=timezone.utc)
    events = tuple(SimpleNamespace(event_time=baseline + timedelta(seconds=seconds))
        for seconds in (-1, 0, 1))
    coverage = dict(complete=True, covered_from_ms=int((baseline-timedelta(seconds=1)).timestamp()*1000),
        covered_through_ms=int((baseline+timedelta(seconds=2)).timestamp()*1000))
    session = SimpleNamespace(adapter=SimpleNamespace(funding_events=lambda: events,
        funding_coverage=lambda: coverage))
    adapter = object.__new__(DemoPortfolioAdapter)
    adapter.session = session
    adapter.funding_since = None
    assert adapter.funding_events() == events
    adapter.funding_since = baseline
    assert adapter.funding_events() == events[1:]
    assert session.adapter.funding_events() == events
    assert adapter.funding_coverage()['complete']
    coverage['covered_from_ms'] = int(baseline.timestamp()*1000)+1
    assert not adapter.funding_coverage()['complete']
    assert coverage['complete']
    coverage['covered_from_ms'] = int(baseline.timestamp()*1000)-1
    coverage['complete'] = False
    assert not adapter.funding_coverage()['complete']


def test_public_attribution_keeps_postbaseline_unknown_payments_blocking(tmp_path):
    from decimal import Decimal
    from factorlab.trading.capital_funding import attribute_funding
    from factorlab.trading.contracts import FundingEvent
    from factorlab.trading.portfolio_execution import PortfolioStore

    baseline = datetime(2026, 11, 28, 15, 8, tzinfo=timezone.utc)
    observed = baseline + timedelta(seconds=2)
    def payment(seconds):
        return FundingEvent(account_id='demo', tran_id=str(seconds), symbol='DOGEUSDT',
            asset='USDT', income_type='FUNDING_FEE', amount=Decimal('-.1'),
            event_time=baseline + timedelta(seconds=seconds), source='official',
            event_id=str(seconds))
    events = [payment(-1)]
    coverage = dict(complete=True, covered_from_ms=int(baseline.timestamp()*1000)-1000,
        covered_through_ms=int(observed.timestamp()*1000))
    adapter = object.__new__(DemoPortfolioAdapter)
    adapter.funding_since = baseline
    adapter.session = SimpleNamespace(adapter=SimpleNamespace(
        funding_events=lambda: tuple(events), funding_coverage=lambda: coverage))
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    try:
        def attribution():
            return attribute_funding(store, 'demo', adapter.funding_events(),
                adapter.funding_coverage(), observed)
        assert attribution().complete
        events.append(payment(1))
        result = attribution()
        assert not result.complete
        assert result.unattributed_events == ('1',)
        assert len(events) == 2
    finally:
        store.close()
