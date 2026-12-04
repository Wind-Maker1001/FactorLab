from decimal import Decimal

from factorlab.experiments.grid_funding import position_settlements
from tools.research.overlay_traded_grid_funding import project_events


def test_recovered_fields_ignore_old_account_and_settle_before_tie():
    events = project_events([
        dict(time='2026-07-13T08:00:00+00:00', rate='.01', mark_price='200',
             rate_type='Regular', quantity='999', funding='999'),
        dict(time='2026-07-13T09:00:00+00:00', rate='-.02', mark_price='201',
             rate_type='Special', quantity='999', funding='999')])
    trades = [dict(event_time='2026-07-13T08:00:00+00:00', executed_shares='.07', side='BUY')]
    flows = position_settlements(trades, events)
    assert flows[0]['quantity'] == 0
    assert flows[0]['funding'] == 0
    assert flows[0]['tie_alternative'] == Decimal('-.14')
    assert flows[1]['quantity'] == Decimal('.07')
    assert flows[1]['funding'] == Decimal('.2814')
    assert sum(r['funding'] for r in flows if r['rate_type'] == 'Regular') == 0
    assert sum(r['funding'] for r in flows) == Decimal('.2814')
