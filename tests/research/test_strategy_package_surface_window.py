"""Market-calendar and economic binding of replay-derived P19 rows."""
from dataclasses import replace
import json
import os
from pathlib import Path

import pandas as pd
import pytest

from factorlab.research.parameter_surface import Candidate, SurfaceContext
from factorlab.research.strategy_package_receipts import replay_surface_binding, surface_row_from_replay
from factorlab.research.strategy_package_replay import run_replay
from tests.research.test_strategy_package_replay import fixture


def context_for(out, inputs, *, ppy=252, benchmark='benchmark'):
    if os.environ.get('FACTORLAB_SURFACE_WHEEL_COMMIT'):
        import factorlab
        assert 'site-packages' in str(Path(factorlab.__file__))
        build = json.loads(Path(factorlab.__file__).parent.joinpath(
            'resources/research-build.json').read_text())
        assert build['commit'] == os.environ['FACTORLAB_SURFACE_WHEEL_COMMIT']
    binding = replay_surface_binding(out, inputs)
    return SurfaceContext('fixture:1', 'window', 'VALIDATION', binding['start'].isoformat(),
        binding['end'].isoformat(), 'SYNTHETIC', binding['cost_definition'], benchmark,
        ppy, 'SYNTHETIC')


@pytest.mark.parametrize('market', ['us_equity', 'china_ashare'])
def test_market_calendar_holiday_weekend_and_warmup(tmp_path, market):
    release, definition, inputs = fixture(tmp_path, market)
    # Monday is an explicit market closure; Tuesday's final session follows a weekend.
    calendar = json.loads(inputs['calendar'].read_text())
    calendar['sessions'] = [r for r in calendar['sessions'] if r['date'] != '2026-11-23']
    inputs['calendar'].write_text(json.dumps(calendar))
    definition['window']['end'] = '2026-11-24T23:59:59Z'
    inputs['benchmark'].write_text(json.dumps([
        dict(date=r['date'], benchmark_nav=1.) for r in calendar['sessions']
        if '2026-11-17' <= r['date'] <= '2026-11-24']))
    out = tmp_path / 'out'
    run_replay(release, definition, inputs, out)
    context = context_for(out, inputs)
    candidate = Candidate('causal', 'one', {'cap': .8})
    row = surface_row_from_replay(out, candidate=candidate, context=context, inputs=inputs)
    assert row.context == context
    evaluation_path = out / 'evaluation.json'
    original = json.loads(evaluation_path.read_text())
    assert original['context']['calendar'] == [
        '2026-11-17', '2026-11-18', '2026-11-19', '2026-11-20', '2026-11-24']
    for changed in (replace(context, start='2026-11-16T00:00:00Z'),
                    replace(context, end='2026-11-26T00:00:00Z')):
        with pytest.raises(ValueError, match='window differs'):
            surface_row_from_replay(out, candidate=candidate, context=changed, inputs=inputs)
    with pytest.raises(ValueError, match='economic identity'):
        surface_row_from_replay(out, candidate=candidate,
            context=replace(context, cost_definition='invented common costs'), inputs=inputs)
    for mode in ('missing', 'duplicate', 'warmup', 'context'):
        changed = json.loads(json.dumps(original))
        daily = changed['tables']['daily']['data']
        if mode == 'missing':
            daily.pop(1)
        elif mode == 'duplicate':
            daily.insert(1, daily[0])
        elif mode == 'warmup':
            daily[0]['date'] = '2026-11-16T00:00:00.000'
        else:
            changed['context']['calendar'] = changed['context']['calendar'][1:]
        evaluation_path.write_text(json.dumps(changed))
        with pytest.raises(ValueError, match='calendar differs'):
            surface_row_from_replay(out, candidate=candidate, context=context, inputs=inputs)
    evaluation_path.write_text(json.dumps(original))
    # Pinned economic receipts cannot be replaced by a shared human label.
    fees = json.loads(inputs['fees'].read_text())
    fees['periods'][0]['buy_bps'] = 20
    original_fees = inputs['fees'].read_text()
    inputs['fees'].write_text(json.dumps(fees))
    cost_out = tmp_path / 'different_cost'
    run_replay(release, definition, inputs, cost_out)
    with pytest.raises(ValueError, match='economic identity'):
        surface_row_from_replay(cost_out, candidate=candidate, context=context, inputs=inputs)
    inputs['fees'].write_text(original_fees)
    # Even distinct close-clock windows on the same civil day cannot collide.
    definition['window']['start'] = '2026-11-17T22:00:00Z'
    intraday = tmp_path / 'intraday'
    run_replay(release, definition, inputs, intraday)
    assert replay_surface_binding(intraday, inputs)['calendar'] != original['context']['calendar']
    with pytest.raises(ValueError, match='economic identity'):
        surface_row_from_replay(intraday, candidate=candidate, context=context, inputs=inputs)
    # A real second replay with a shorter declared window cannot inherit this context.
    definition['window']['start'] = '2026-11-18T00:00:00Z'
    other = tmp_path / 'other'
    run_replay(release, definition, inputs, other)
    with pytest.raises(ValueError, match='window differs'):
        surface_row_from_replay(other, candidate=Candidate('causal', 'two', {'cap': 1.}),
            context=context, inputs=inputs)


def test_usdm_surface_contiguous_utc_dates(tmp_path):
    from tests.research.test_strategy_package_funding import fixture as funding_fixture
    from factorlab.research.strategy_package_funding import run_funding_replay
    release, definition, inputs = funding_fixture(tmp_path)
    records = json.loads(inputs['events'].read_text())
    for index, record in enumerate(records):
        old = record['event']['event_time']
        new = old.replace('2026-11-16', f'2026-11-{16 + index}')
        records[index] = json.loads(json.dumps(record).replace(old, new))
    inputs['events'].write_text(json.dumps(records))
    out = tmp_path / 'out'
    run_funding_replay(release, definition, inputs, out)
    context = context_for(out, inputs, ppy=365, benchmark='cash')
    candidate = Candidate('funding', 'one', {'weight': .4})
    surface_row_from_replay(out, candidate=candidate, context=context, inputs=inputs)
    path = out / 'evaluation.json'
    evaluation = json.loads(path.read_text())
    evaluation['tables']['daily']['data'].pop(1)
    evaluation['context']['calendar'].pop(1)
    path.write_text(json.dumps(evaluation))
    with pytest.raises(ValueError, match='calendar differs'):
        surface_row_from_replay(out, candidate=candidate, context=context, inputs=inputs)
