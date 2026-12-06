"""Summarize a registered real-sample artifact without redistributing market rows."""
import argparse
from decimal import Decimal
import json
from pathlib import Path


def summarize(path):
    study = json.loads(Path(path).read_text(encoding='utf-8'))
    assert [s['bars'] for s in study['sources']] == [2160, 2160]
    assert [s['funding_events'] for s in study['sources']] == [270, 268]
    assert study['shared_funding_times'] == 225
    assert study['qualification'] == 'DATA_LIMITED'
    maximum_nav = maximum_funding = Decimal(0)
    cases = []
    for case in study['cases']:
        for index, leg in enumerate(case['legs']):
            assert len(leg['funding_events']) == (270, 268)[index]
            assert leg['historical_actual_funding'] is None
            assert leg['historical_actual_net_return'] is None
            maximum_nav = max(maximum_nav, abs(Decimal(leg['nav_residual'])))
            maximum_funding = max(maximum_funding, abs(Decimal(leg['funding_residual'])))
        decomposition = case['price_decomposition']
        assert abs(Decimal(decomposition['total_reference_price_pnl'])
                   - Decimal(decomposition['common_underlying_reference'])
                   - Decimal(decomposition['cross_venue_spread_change_and_entry_rounding'])) < Decimal('1e-20')
        if case['report_value'] is not None:
            # The published sensitivity uses an initial 1 USD/USDT conversion.
            assert abs(Decimal(case['report_value']) - Decimal(case['initial_capital'])
                       - Decimal(case['report_asset_pnl']) - Decimal(case['report_fx_pnl'])) < Decimal('1e-18')
        cases.append(dict(scenario=case['scenario'], directions=case['directions'],
            scenario_economic_nav_usdt=case['final_economic_nav'],
            scenario_return=case['return_fraction'], report_value=case['report_value'],
            price_pnl=str(sum((Decimal(l['price_pnl']) for l in case['legs']), Decimal(0))),
            observed_event_scenario_funding=str(sum((Decimal(l['funding']) for l in case['legs']), Decimal(0))),
            fees=str(sum((Decimal(l['fees']) for l in case['legs']), Decimal(0))),
            financing_and_borrow=str(sum((Decimal(l['financing_cost']) + Decimal(l['borrow_cost']) for l in case['legs']), Decimal(0)))))
    assert maximum_nav < Decimal('1e-7')
    assert maximum_funding < Decimal('1e-7')
    return dict(schema_version=1, qualification=study['qualification'], sources=study['sources'],
        observed_window=study['observed_window'], holding_window=study['holding_window'],
        shared_funding_times=study['shared_funding_times'], cases=cases,
        maximum_nav_residual=str(maximum_nav), maximum_funding_residual=str(maximum_funding),
        performance=study['performance'], study_artifact_bytes=Path(path).stat().st_size)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--study', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    value = summarize(args.study)
    with Path(args.output).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write('\n')
    print(json.dumps({key: value[key] for key in
        ('qualification', 'maximum_nav_residual', 'maximum_funding_residual', 'performance')}, indent=2))


if __name__ == '__main__':
    main()
