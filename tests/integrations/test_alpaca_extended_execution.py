"""Explicit extended-hours payload, feed and admission boundaries."""
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pandas as pd

from factorlab.integrations.alpaca.market_data.inputs import Instrument, execution_quote

from factorlab.integrations.alpaca.adapter import intent_from_order
from factorlab.integrations.alpaca.models import order_parameters
from factorlab.integrations.alpaca.market_data.client import MarketDataClient, Credentials, Response
from factorlab.trading.contracts import OrderType
from test_alpaca_execution import ASSET, adapter, intent, order


def test_extended_payload_and_recovery_identity():
    original = intent()
    assert 'extended_hours' not in order_parameters(original, ASSET)
    extended = replace(original, extended_hours=True)
    assert order_parameters(extended, ASSET)['extended_hours'] is True
    assert intent_from_order(dict(order(), extended_hours=True)) == extended
    with pytest.raises(ValueError, match='LIMIT DAY'):
        order_parameters(replace(extended, order_type=OrderType.MARKET, limit_price=None), ASSET)


def test_overnight_feed_is_latest_only_and_never_falls_back():
    calls = []
    def request(url, headers, timeout):
        calls.append(url)
        return Response(200, {}, {'quotes': {}})
    client = MarketDataClient(Credentials('fake', 'fake'), feed='overnight', request=request)
    client.latest('quotes', ['AAPL'])
    assert 'feed=overnight' in calls[0]
    with pytest.raises(ValueError, match='overnight history requires an explicit boats history client'):
        client.history('quotes', ['AAPL'], '2026-12-01', '2026-12-02')
    assert len(calls) == 1


def test_stage_aware_quote_preserves_causality_and_default_regular_gate():
    day = pd.Timestamp('2026-12-08')
    stage = SimpleNamespace(phase='OVERNIGHT', trading_date=day)
    calendar = SimpleNamespace(regular_session=lambda at: None, phase_at=lambda at: stage)
    instrument = Instrument('asset', 'AAPL', pd.Timestamp('2026-12-08T01:00Z'))
    kwargs = dict(calendar=calendar, received_at='2026-12-08T01:00:02Z',
                  now='2026-12-08T01:00:03Z', feed='boats', required_feed='boats',
                  decision_window=('2026-12-08T01:00Z', '2026-12-08T02:00Z'))
    row = dict(t='2026-12-08T01:00:01Z', bp=100, ap=101)
    assert execution_quote(row, instrument, **kwargs).validity_reasons == ('outside_regular_session',)
    quote = execution_quote(row, instrument, allowed_phases=['OVERNIGHT'], **kwargs)
    assert quote.valid and quote.phase == 'OVERNIGHT' and quote.session == day
    assert quote.event_at < quote.received_at
    stale = execution_quote(dict(row, t='2026-12-08T00:40Z'), instrument,
                            allowed_phases=['OVERNIGHT'], **kwargs)
    assert 'stale_event' in stale.validity_reasons


def test_extended_flag_reaches_actual_post(tmp_path):
    instance, official = adapter(tmp_path)
    instance.calendar = SimpleNamespace(phase_at=lambda at: SimpleNamespace(phase='REGULAR'))
    instance.clock = lambda: datetime(2026, 11, 24, 15, tzinfo=timezone.utc)
    transport = instance.http.transport
    payloads = []
    def capture(method, path, params, body):
        response = transport(method, path, params, body)
        if method == 'POST':
            payloads.append(body)
            response[1]['extended_hours'] = body.get('extended_hours', False)
            official.orders[body['client_order_id']]['extended_hours'] = True
        return response
    instance.http.transport = capture
    instance.submit_order(replace(intent(), extended_hours=True))
    assert payloads[0]['extended_hours'] is True
    assert instance.store.order('alp-test')[0].extended_hours is True
